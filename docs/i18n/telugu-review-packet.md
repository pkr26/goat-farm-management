# Telugu native-review packet

Every Telugu string a worker acts on in a duty, a herd round, a refusal or the kidding
history, with its English source. No native Telugu speaker wrote these strings: the
agents that did used the glossary below. This packet is for frontend-03's native-speaker
session (UI decision 8), which reviews every row, not only the flagged ones.

**Generated: do not edit.** `frontend/scripts/build-telugu-review-packet.mjs` builds this
file from `frontend/src/lib/i18n/en.ts`, `te.ts` and `frontend/src/lib/enum-labels.ts`,
and `frontend/src/lib/i18n/review-packet.test.ts` fails when it differs from a fresh
build, so a new or changed string cannot skip the review. After a catalog change, run
`node scripts/build-telugu-review-packet.mjs` from `frontend/`. Corrections go into
`te.ts` (a glossary word into `te-glossary.ts`), then rebuild.

## The gate before release to workers (UI decision 8)

1. **Crew word test.** Fifteen minutes in the shed with 5 crew members. A word passes
   when 4 of 5 name it or pick it unaided. Test the pen word first: దొడ్డి / దొడ్లు.
   If it fails, or reads as 'toilet', switch to కొట్టం / కొట్టాలు (te-glossary.ts lists
   every form to replace). Read out the screening walkthrough's opening,
   'ఒక్కో దొడ్డి దగ్గరికి వెళ్లండి' (screening.check.description), and check that nobody hears
   'go to the toilet'. Then test the deworming word: నులిపురుగుల మందు, never
   పురుగుల మందు (insecticide). If the crew says నట్టల మందు, switch to it
   (te-glossary.ts, TE_CORE_TERMS.deworm).
2. **Second reviser.** A second native Telangana Telugu speaker, not the first reviewer,
   revises every row (ISO 17100 5.3.3).
3. **360 px tablet screenshots.** Both reviewers sign off the Telugu screens at 360 px
   width: the worker board, the duty list, the herd-round panel and the kidding history.
4. **Manual IME check** on a real Android phone (Gboard Telugu) and on an iPad. On the
   health page, open a herd round's panel, type a Telugu reason, commit each word with
   Enter, and confirm that nothing posts until the final Enter
   (`health-round-progress.tsx`, `onReasonKeyDown`).

Record the results in the sign-off notes, not in this file: both reviewers' names and
dates, the word-test tally, the IME check on each device, the screenshots, and every
correction.

## The glossary in force

- Pen: దొడ్డి / దొడ్లు, provisional until the crew word test.
- Herd: మంద. Heat: ఎద. Medicine withdrawal: మందు అవశేష కాలం.
- Duty: పని / పనులు. Dip: ముంచడం. Farm: ఫారం (never a form).
- Deworming: నులిపురుగుల మందు (plural నులిపురుగుల మందులు), provisional until the crew word test.
- Opening a form: వివరాలు నమోదు చేయండి.
- The husbandry words (udder, colostrum, weaning, disinfect, Goat Pox and the rest) are
  pinned by `TERM_RULES` in `frontend/src/lib/i18n/glossary.test.ts`.

## How to read a row

- **Key**: the catalog key, or the enum code. **English**: the source. **Telugu**: what
  the worker sees. **Flag**: why to look twice; a blank flag still needs the review.
- Braces are filled in at run time: `{tag}` an ear tag (G-101), `{bucket}` a pen's name
  (గర్భం B, ప్రసూతి), `{date}` and `{kidding_date}` a date, `{month} {year}` the round's
  month, `{components}` vaccine names, `{count}` a number. Check the case ending after a
  brace, and that a `One` or `_one` key reads in the singular.
- Some titles as the tablet shows them:
  - G-101 ను గర్భం B దొడ్డికి మార్చండి (గర్భం 100వ రోజు — దాణా పెంపు)
  - G-101 పిల్లలకు పాలు మాన్పించండి; తల్లి మేక → విశ్రాంతి
  - [బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల
  - [బ్యాచ్ #13] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఆడ మేకలు ఫౌండేషన్ దొడ్డికి, మగ మేకలు మగ పిల్లలు దొడ్డికి విడుదల
  - మేక పిల్లలకు 3 నెలల మొదటి టీకాలు (డిసెంబర్ 2026): గాలికుంటు (FMD), PPR, మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)

338 rows, 156 flagged.

## 1. Duty titles

The title of every duty the app generates (taskGen.*), on the duty board and the worker tablet, and the batch label in front of each quarantine duty (tasks.batchDutyTitle).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `taskGen.pregnancy_check` | Pregnancy check: {tag} (bred {breeding_date}) | గర్భ పరీక్ష: {tag} (జత {breeding_date}) |  |
| `taskGen.return_to_heat_watch` | Return-to-heat watch: {tag} — days 18–21 post-service; a standing heat means the service failed; record the observation early | మళ్లీ ఎదకు వస్తుందేమో గమనించండి: {tag} — జత అయిన తర్వాత 18–21 రోజుల్లో; మళ్లీ ఎదకు వచ్చి మేకపోతును ఎక్కనిస్తే జత విఫలమైంది; చూసినది వెంటనే నమోదు చేయండి |  |
| `taskGen.pre_kidding_vaccine` | Pre-kidding ET+TT vaccine: {tag} | ప్రసూతికి ముందు ET+TT టీకా: {tag} |  |
| `taskGen.pre_kidding_vaccine_booster` | Pre-kidding ET+TT vaccine booster: {tag} | ప్రసూతికి ముందు ET+TT టీకా బూస్టర్: {tag} |  |
| `taskGen.move_to_delivery` | Move {tag} to {bucket} (kidding in ~2 weeks) | {tag} ను {bucket} దొడ్డికి మార్చండి (సుమారు 2 వారాల్లో ప్రసవం) |  |
| `taskGen.move_to_pregnancy_late` | Move {tag} to {bucket} (gestation day 100 — ration step-up) | {tag} ను {bucket} దొడ్డికి మార్చండి (గర్భం 100వ రోజు — దాణా పెంపు) | Changed in te-fu-01 from 'పశుగ్రాసం పెంపు' (more fodder): the day-100 step-up raises the concentrate share from 25% to 40% (PREGNANCY_LATE feeds LACTATING_60_40). |
| `taskGen.birthing_kit_check` | Birthing kit check: {tag} due {kidding_date} — 7% iodine+cup, towels, disinfected scissors, lubricant, gloves, lamp, thermometer, tube+syringe, colostrum+electrolytes, weigh sling, ear tags+applicator | జనన కిట్ సరిచూడటం: {tag} — {kidding_date} నాటికి — 7% అయోడిన్+కప్పు, తువ్వాళ్లు, క్రిమిసంహారక మందుతో శుభ్రం చేసిన కత్తెర, లూబ్రికెంట్, గ్లౌజులు, లాంప్, థర్మామీటర్, ట్యూబ్+సిరంజి, జున్ను పాలు+ఎలక్ట్రోలైట్లు, బరువు తూచే జోలె, చెవి ట్యాగులు+అప్లికేటర్ | Changed in te-fu-01 from 'శుభ్రం చేసిన కత్తెర' (cleaned scissors): the Farm Manager packs disinfected scissors for the navel cord. |
| `taskGen.kidding_watch` | Kidding watch: {tag} (due {kidding_date}) — check udder fill, tail-head ligaments, vulva discharge | పిల్లల గమనింపు: {tag} ({kidding_date} నాటికి) — పొదుగు నిండిందా, తోక మొదలు దగ్గర కండరాలు (లిగమెంట్లు) వదులయ్యాయా, యోని నుంచి స్రావం వస్తుందా చూడండి | Heading 'పిల్లల గమనింపు' (watching the kids) for 'Kidding watch', while the duty chip says 'పిల్లల కోసం గమనింపు' (taskCategory.KIDDING_WATCH) and the owner's overview 'కిడ్డింగ్ వాచ్' (owner.overview.watch). Option: 'ఈత గమనింపు' for all of them. Change kidding_watch, kidding_watch_due, the chip and owner.overview.watch / owner.overview.description together. · 'కండరాలు (లిగమెంట్లు)': కండరాలు are muscles, not the tail-head ligaments that slacken before kidding. Give the crew's word. |
| `taskGen.kidding_watch_due` | Kidding watch: {tag} (due {kidding_date}) — labor watch through the night; assist after 30 min straining w/o progress; call vet if 15–20 min unresolved | పిల్లల గమనింపు: {tag} ({kidding_date} నాటికి) — రాత్రంతా ప్రసవ గమనింపు; 30 నిమిషాలు శ్రమించి పురోగతి లేకపోతే సహాయం చేయండి; 15–20 నిమిషాల్లో సరికాకపోతే వెట్ కు కాల్ చేయండి | Heading 'పిల్లల గమనింపు' (watching the kids) for 'Kidding watch', while the duty chip says 'పిల్లల కోసం గమనింపు' (taskCategory.KIDDING_WATCH) and the owner's overview 'కిడ్డింగ్ వాచ్' (owner.overview.watch). Option: 'ఈత గమనింపు' for all of them. Change kidding_watch, kidding_watch_due, the chip and owner.overview.watch / owner.overview.description together. |
| `taskGen.kidding_due` | Kidding due: {tag} | ప్రసవం రానుంది: {tag} |  |
| `taskGen.wean_kids` | Wean kids of {tag}; doe → {bucket} | {tag} పిల్లలకు పాలు మాన్పించండి; తల్లి మేక → {bucket} | 'తల్లి మేక → {bucket}' (doe → pen) is an arrow, not an instruction. Option: 'తల్లి మేకను {bucket} దొడ్డికి మార్చండి'. |
| `taskGen.move_to_resting` | Move {tag} to {bucket} after postpartum recovery | ప్రసవానంతర కోలుకోవడం తర్వాత {tag} ను {bucket} దొడ్డికి మార్చండి |  |
| `taskGen.post_kidding_dam_check` | Post-kidding dam check: {tag} — placenta passed? udder/mastitis check, warm water, light feed, clean hindquarters | ప్రసవం తర్వాత తల్లి పరీక్ష: {tag} — మాయ పడిందా? పొదుగు పరీక్ష (పొదుగు వాపు/మాస్టైటిస్), గోరువెచ్చని నీళ్లు, తేలిక మేత, వెనుక భాగం శుభ్రం చేయండి |  |
| `taskGen.kidding_stall_cleanout` | Clean & disinfect kidding stall: {tag} — remove soiled bedding, disinfect, re-bed dry | ప్రసూతి గది శుభ్రం & క్రిమిసంహారం: {tag} — మురికైన గడ్డి పరుపు తీసేయండి, క్రిమిసంహారక మందు చల్లండి, పొడి గడ్డి పరుపు వేయండి | 'గడ్డి పరుపు' for bedding (frontend-01's glossary word): confirm the crew says it, or give their word (for example పక్క). · 'ప్రసూతి గది' calls the kidding stall a room; the pens are దొడ్లు everywhere else. |
| `taskGen.kid_support` | Kid support: bottle-feed / colostrum replacer for {tag}'s litter | పిల్లల సహాయం: {tag} పిల్లలకు బాటిల్ పాలు / జున్ను పాలకు బదులు ఇచ్చే పొడి (రీప్లేసర్) |  |
| `taskGen.kid_coccidiosis_check` | Kid coccidiosis check: {tag}'s litter at 4 weeks — look for scours, take a pen dung sample for oocysts; coccidiostat only as the vet plan says | పిల్లల రక్త విరేచనాల (కాక్సిడియోసిస్) పరీక్ష: {tag} పిల్లలకు 4 వారాలు — పిల్లలకు విరేచనాలు ఉన్నాయేమో చూడండి, దొడ్డిలో పేడ నమూనా తీసి పరీక్ష చేయించండి; కాక్సిడియోసిస్ మందు వెట్ చెప్పినట్లే ఇవ్వండి |  |
| `taskGen.kid_weaning_parasite_check` | Weaning parasite check: {tag}'s kids — FAMACHA eyelid score and a pooled dung egg count; deworm only the kids the results or the vet call for | పాలు మాన్పించే రోజు పురుగుల పరీక్ష: {tag} పిల్లలు — ఫామాచా కనురెప్ప రంగు స్కోరు, అన్ని పిల్లల పేడ కలిపి గుడ్ల లెక్క; పరీక్ష ఫలితం లేదా వెట్ చెప్పిన పిల్లలకే నులిపురుగుల మందు వేయండి | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. The worm check itself stays 'పురుగుల పరీక్ష'. |
| `taskGen.rebreed` | Re-breed {tag} (resting complete — flush window done) | {tag} ను తిరిగి జత చేయండి (విశ్రాంతి పూర్తి — ఫ్లషింగ్ సమయం ముగిసింది) |  |
| `taskGen.fmd_vaccination_round` | FMD vaccination round ({month} {year}) — listed animals only (young kids get it in the kids' rounds); close via a bucket/batch vaccine health event | FMD టీకా రౌండ్ ({month} {year}) — లిస్టులో ఉన్న మేకలకు మాత్రమే (చిన్న పిల్లలకు మేక పిల్లల టీకా రౌండ్లలో వేస్తారు); దొడ్డి/బ్యాచ్ టీకా ఆరోగ్య నమోదుతో మూసివేయండి |  |
| `taskGen.ppr_vaccination_round` | PPR annual vaccination round ({year}) — listed animals only (young kids get it in the kids' rounds) | PPR వార్షిక టీకా రౌండ్ ({year}) — లిస్టులో ఉన్న మేకలకు మాత్రమే (చిన్న పిల్లలకు మేక పిల్లల టీకా రౌండ్లలో వేస్తారు) |  |
| `taskGen.et_hs_premonsoon_round` | ET + HS pre-monsoon round ({year}) — listed animals only (kids too young for ET get it in the kids' rounds) | ET + HS వర్షాకాలపు ముందు రౌండ్ ({year}) — లిస్టులో ఉన్న మేకలకు మాత్రమే (ET వయసు రాని పిల్లలకు మేక పిల్లల టీకా రౌండ్లలో వేస్తారు) |  |
| `taskGen.goat_pox_round` | Goat Pox round ({year}) | మేకల మశూచి (గోట్ పాక్స్) రౌండ్ ({year}) |  |
| `taskGen.ccpp_round` | CCPP round ({year}) | CCPP రౌండ్ ({year}) |  |
| `taskGen.young_stock_first_dose_round` | Kids' first vaccinations at {age_months} months ({month} {year}): {components} — listed kids only (younger kids get theirs in a later month's round) | మేక పిల్లలకు {age_months} నెలల మొదటి టీకాలు ({month} {year}): {components} — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు) | Changed in te-fu-01 from 'తర్వాతి నెల రౌండ్‌లో' (next month's round): a kid too young now may wait several months. |
| `taskGen.young_stock_booster_round` | Booster round ({month} {year}): {components} — listed animals only (their second dose is due; animals first dosed in the last few weeks are not due yet) | బూస్టర్ టీకా రౌండ్ ({month} {year}): {components} — లిస్టులో ఉన్న మేకలకు మాత్రమే (వాటికి రెండో డోసు సమయం వచ్చింది; ఈ మధ్యే మొదటి డోసు పడిన మేకలకు ఇంకా సమయం రాలేదు) |  |
| `taskGen.quarantine_release_catch_up_round` | Catch-up after quarantine (batch #{batch_id}): {components} — the herd had this vaccine while the batch was in quarantine; listed animals only | క్వారంటైన్ తర్వాత మిగిలిన టీకా (బ్యాచ్ #{batch_id}): {components} — బ్యాచ్ క్వారంటైన్‌లో ఉన్నప్పుడు మందకు ఈ టీకా వేశారు; లిస్టులోని మేకలకు మాత్రమే | New in hfu-02 (quarantine release joins open rounds); no native speaker has read it. |
| `taskGen.deworming_round` | Deworming round ({month} {year}) — adults; kids 1–6 months every 3 months | నులిపురుగుల మందు రౌండ్ ({month} {year}) — పెద్ద మేకలు; 1–6 నెలల పిల్లలకు ప్రతి 3 నెలలకు | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `taskGen.hoof_trimming_round` | Hoof trimming round (6-monthly) — trim all ages, heel to toe | గిట్టల కత్తిరింపు రౌండ్ (6 నెలలకు ఒకసారి) — అన్ని వయసుల మేకలకు, మడమ నుండి ముందు వరకు |  |
| `taskGen.ectoparasite_spray_round` | Ectoparasite spray/dip round (Butox/deltamethrin) — never heavily pregnant does | బాహ్య పరాన్నజీవి మందు పిచికారీ/మందు నీళ్లలో ముంచే రౌండ్ (బ్యుటాక్స్/డెల్టామెత్రిన్) — బరువుగా గర్భం ఉన్న ఆడ మేకలకు అస్సలు వద్దు | 'బాహ్య పరాన్నజీవి' (ectoparasite) is textbook Telugu. Name what the crew sprays for (ticks and lice: గోమార్లు, పేలు). · 'మందు నీళ్లలో ముంచే' (the dip) uses the glossary's dip word ముంచ: confirm the crew says it for the acaricide bath (te-fu-02). |
| `taskGen.shed_disinfection_round` | Shed disinfection round — disinfect + lime; extra attention to kidding pens | షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి దొడ్లపై ప్రత్యేక శ్రద్ధ |  |
| `taskGen.monthly_weighing_round` | Monthly weighing round — record weights; grow-out buckets first | నెలవారీ బరువు రౌండ్ — బరువులు నమోదు చేయండి; పెరుగుదల దొడ్లు ముందు |  |
| `taskGen.famacha_round` | FAMACHA scoring round — check eyelid conjunctiva color (anemia); score and treat scores 4-5 | ఫామాచా స్కోరింగ్ రౌండ్ — కింది కనురెప్ప లోపలి రంగు చూసి రక్తహీనత తనిఖీ చేయండి; 4-5 స్కోరు వచ్చిన మేకలకు చికిత్స ఇవ్వండి |  |
| `taskGen.morning_feed_routine` | Morning routine: sweep bunks before the 6:30 AM feeding | ఉదయం దినచర్య: ఉదయం 6:30 మేతకు ముందు దాణా తొట్లు ఊడ్చండి |  |
| `taskGen.daily_water_check` | Water check: check and refill all water troughs | నీరు చూడటం: అన్ని నీటి తొట్లు చూసి నింపండి |  |
| `taskGen.feed_reorder` | Reorder {ingredient}: {qty_on_hand} kg on hand (reorder level {reorder_level} kg) | {ingredient} తిరిగి కొనండి: {qty_on_hand} కిలో మిగిలింది (రీఆర్డర్ స్థాయి {reorder_level} కిలో) |  |
| `taskGen.feed_reorder_group` | Buy feed: {count} items below their alert level | మేత కొనండి: {count} రకాలు హెచ్చరిక స్థాయి కంటే తక్కువ ఉన్నాయి |  |
| `taskGen.feed_reorder_group_one` | Buy feed: {count} item below its alert level | మేత కొనండి: {count} రకం హెచ్చరిక స్థాయి కంటే తక్కువ ఉంది |  |
| `taskGen.buck_rotation` | Rotate/replace buck {tag} — {age_months} months old (inbreeding management) | మగ మేక {tag} మార్చండి/భర్తీ చేయండి — {age_months} నెలల వయసు (అంతఃసంతాన నిర్వహణ) | 'అంతఃసంతాన నిర్వహణ' (inbreeding management) is textbook Telugu. Give the crew's phrasing (for example, so that a buck does not cover his own daughters). |
| `taskGen.insurance_renewal` | Insurance renewal due: policy {policy_number} | భీమా నవీకరణ గడువు: పాలసీ {policy_number} |  |
| `taskGen.quarantine_arrival_inspection` | Day 0–1: arrival inspection — dehydration (skin tent/gums), injuries, lameness, temperature; isolate sick immediately; handle quarantine animals LAST (dedicated boots/tools) | రోజు 0–1: రాక పరీక్ష — నీరు తగ్గడం (చర్మం/చిగుళ్లు), గాయాలు, కుంటి నడక, జ్వరం; అనారోగ్య మేకలను వెంటనే విడదీయండి; క్వారంటైన్ మేకల పనులు మిగతా అన్ని మేకల తర్వాత చివర్లో చేయండి (వాటికే వేరు బూట్లు/పనిముట్లు) |  |
| `taskGen.quarantine_rest` | Days 1–3: rest, electrolyte/jaggery water, dry roughage only, zero grain | రోజులు 1–3: విశ్రాంతి, ఎలక్ట్రోలైట్/బెల్లం నీళ్లు, ఎండు మేత మాత్రమే — దాణా/ధాన్యం అస్సలు పెట్టకండి |  |
| `taskGen.quarantine_deworm` | Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC | రోజు 4: నులిపురుగుల మందు — ఆల్బెండజోల్/క్లోసాంటెల్ నోటి ద్వారా + ఇవెర్మెక్టిన్ ఇంజెక్షన్ చర్మం కింద | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `taskGen.quarantine_liver_tonic` | Days 5–9: liver tonic in water + Vitamin AD3E injection | రోజులు 5–9: నీటిలో లివర్ టానిక్ + విటమిన్ AD3E ఇంజెక్షన్ |  |
| `taskGen.quarantine_ppr_vaccine` | Day 10: vaccinate PPR (live viral, SC) | రోజు 10: PPR టీకా (లైవ్ వైరల్, చర్మం కింద) |  |
| `taskGen.quarantine_fecal_exam` | Day 13: fecal/dung sample exam — confirm day-4 deworm efficacy (record the result as a 'Fecal exam' health event) | రోజు 13: మల/పేడ నమూనా పరీక్ష — రోజు 4 నులిపురుగుల మందు పనిచేసిందా ధృవీకరించండి (ఫలితాన్ని 'మల పరీక్ష' ఆరోగ్య నమోదుగా రాయండి) | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `taskGen.quarantine_et_tetanus_vaccine` | Day 20: vaccinate ET + Tetanus (toxoid, SC) | రోజు 20: ET + ధనుర్వాతం (టాక్సాయిడ్, చర్మం కింద) టీకా |  |
| `taskGen.quarantine_goat_pox_vaccine` | Day 30: vaccinate Goat Pox (live viral, SC) | రోజు 30: మేకల మశూచి (గోట్ పాక్స్) టీకా (లైవ్ వైరల్, చర్మం కింద) |  |
| `taskGen.quarantine_prerelease_review` | Day 30: fecal recheck + clinical review before release | రోజు 30: విడుదలకు ముందు మళ్లీ మల పరీక్ష + క్లినికల్ సమీక్ష |  |
| `taskGen.quarantine_fmd_vaccine` | Day 40: vaccinate FMD (killed, SC) | రోజు 40: FMD టీకా (నిష్క్రియ రకం, చర్మం కింద) | 'నిష్క్రియ రకం' for a killed (inactivated) vaccine is bookish; check what the vet and crew say. |
| `taskGen.quarantine_release` | Day 45: 10% zinc sulfate footbath → release to {bucket} | రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → {bucket} దొడ్డికి విడుదల | Changed in animals-01-fu from '{bucket} కు', which left the case ending loose after the pen's name ('ఫౌండేషన్ కు విడుదల', and 'మగ పిల్లలు కు' for a plural label), to the move duties' '{bucket} దొడ్డికి'. It now names Foundation, for a batch of females; bought males go to Male kids (quarantine_release_males, _mixed). |
| `taskGen.quarantine_release_males` | Day 45: 10% zinc sulfate footbath → release to the Male kids pen | రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → మగ పిల్లల దొడ్డికి విడుదల | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. A batch of bought males leaves quarantine for the Male kids pen, never the doelings' Foundation pen. It writes the pen out as 'మగ పిల్లల దొడ్డికి' (of the male kids), while _mixed fills the pen's label, 'మగ పిల్లలు దొడ్డికి': pick one form for both. |
| `taskGen.quarantine_release_mixed` | Day 45: 10% zinc sulfate footbath → females to the {female_bucket} pen, males to the {male_bucket} pen | రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఆడ మేకలు {female_bucket} దొడ్డికి, మగ మేకలు {male_bucket} దొడ్డికి విడుదల | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. A batch with both sexes: the crew pens the females and the males apart, as it says. {female_bucket} and {male_bucket} are the pen labels (ఫౌండేషన్, మగ పిల్లలు), so the ending must read right after any label (frontend-03's pen word): 'మగ మేకలు మగ పిల్లలు దొడ్డికి' repeats మగ; check it reads naturally. |
| `taskGen.month.1` | January | జనవరి |  |
| `taskGen.month.2` | February | ఫిబ్రవరి |  |
| `taskGen.month.3` | March | మార్చి |  |
| `taskGen.month.4` | April | ఏప్రిల్ |  |
| `taskGen.month.5` | May | మే |  |
| `taskGen.month.6` | June | జూన్ |  |
| `taskGen.month.7` | July | జులై |  |
| `taskGen.month.8` | August | ఆగస్టు |  |
| `taskGen.month.9` | September | సెప్టెంబర్ |  |
| `taskGen.month.10` | October | అక్టోబర్ |  |
| `taskGen.month.11` | November | నవంబర్ |  |
| `taskGen.month.12` | December | డిసెంబర్ |  |
| `taskGen.programme.fmd` | FMD | గాలికుంటు (FMD) |  |
| `taskGen.programme.ppr` | PPR | PPR |  |
| `taskGen.programme.goat_pox` | Goat Pox | మేకల మశూచి (గోట్ పాక్స్) |  |
| `taskGen.programme.et` | Enterotoxaemia (ET) | చిటుకు రోగం (ET) |  |
| `taskGen.programme.hs` | Haemorrhagic Septicaemia (HS) | గొంతువాపు (HS) |  |
| `taskGen.programme.ccpp` | CCPP | CCPP |  |
| `taskGen.programme.deworming` | Deworming | నులిపురుగుల మందు | New in te-fu-02: the Deworming programme on the herd-round panel (its component option, the coverage lines and the double-dose marker), which showed English. If the crew word test picks నట్టల మందు, change TE_CORE_TERMS.deworm and every deworming row together. |
| `tasks.batchDutyTitle` | [Batch #{batch_id}] {title} | [బ్యాచ్ #{batch_id}] {title} | The batch label in front of every quarantine duty. If 'బ్యాచ్' changes, change health.log.batchTarget, purchases.detail.title and picker.batch.optionLabel with it (section 9). |

## 2. Herd rounds

The herd-round panel on the health page (health.round.*): who a round lists, and why.

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `health.round.title` | Herd round progress | మంద ఆరోగ్య రౌండ్ పురోగతి |  |
| `health.round.explainer` | Start to declare which animals this round covers. Record each required component for every listed animal; exclusions need a reason. | ఈ రౌండ్‌లో ఏ మేకలు ఉంటాయో నమోదు చేయడానికి ప్రారంభించండి. లిస్టులోని ప్రతి మేకకు అవసరమైన ప్రతి భాగాన్ని నమోదు చేయండి; మినహాయింపులకు కారణం అవసరం. | Rewritten in hfu-04; no native speaker has read it. |
| `health.round.start` | Start herd round | మంద రౌండ్ ప్రారంభించండి |  |
| `health.round.progress` | {covered} of {total} targets covered · {excluded} excluded · {remaining} component doses remaining | {total} మేకల్లో {covered} పూర్తి · {excluded} మినహాయింపు · ఇంకా {remaining} భాగ మోతాదులు మిగిలాయి |  |
| `health.round.component` | Component being recorded | నమోదు చేస్తున్న భాగం |  |
| `health.round.pickComponent` | Select a required component | అవసరమైన భాగాన్ని ఎంచుకోండి |  |
| `health.round.snapshot` | Declared on {date} | {date} న నమోదు చేయబడింది |  |
| `health.round.coverage` | Recorded components | నమోదైన భాగాలు |  |
| `health.round.exclusion` | Exclusion reason | మినహాయింపు కారణం |  |
| `health.round.targetLeft` | Left the herd: {status} | మంద నుండి వెళ్లిపోయింది: {status} | New in hfu-07. 'మంద నుండి వెళ్లిపోయింది' (left the herd) is a soft euphemism for a dead animal; confirm the crew reads it as dead, sold or culled ({status} is మరణించింది, అమ్మబడింది or తొలగించబడింది). · 'నుండి' is the written form; Telangana speech says 'నుంచి', and te.ts writes both. Pick one for the catalog (te-fu-02). |
| `health.round.exclude` | Exclude selected targets | ఎంచుకున్న మేకలను మినహాయించండి |  |
| `health.round.add` | Add an animal to this round | ఈ రౌండ్‌లో ఒక మేకను చేర్చండి | Rewritten in hfu-04; no native speaker has read it. |
| `health.round.addAnimal` | Animal to add | చేర్చాల్సిన మేక | Rewritten in hfu-04; no native speaker has read it. |
| `health.round.reason` | Reason for cohort change | మంద మార్పుకు కారణం |  |
| `health.round.selectTarget` | Select {tag} for exclusion | మినహాయించడానికి {tag} ఎంచుకోండి |  |
| `health.round.changed` | Round cohort updated | రౌండ్ మంద నవీకరించబడింది |  |
| `health.round.quarantineNote` | {count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them. If this round is still open when the batch is released, those old enough join it automatically and their quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add them before release. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోయిన మేకలు ఇందులో ఆటోమేటిక్‌గా చేరతాయి, క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు వాటిని చేర్చకండి. | Rewritten in hfu-13 (CCPP/HS catch-up for a released batch); no native speaker has read it. |
| `health.round.quarantineNoteOne` | {count} animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it. If this round is still open when the batch is released, it joins automatically if old enough and its quarantine doses are counted; if it has closed by then, the release puts a catch-up round on the duty board for any CCPP or HS this round gave. Do not add it before release. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోతే అది ఇందులో ఆటోమేటిక్‌గా చేరుతుంది, క్వారంటైన్ మోతాదులు లెక్కలోకి వస్తాయి; అప్పటికే రౌండ్ ముగిసి ఉంటే, ఈ రౌండ్ వేసిన CCPP లేదా HS కోసం విడుదల రోజున ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. విడుదలకు ముందు దాన్ని చేర్చకండి. | Rewritten in hfu-13 (CCPP/HS catch-up for a released batch); no native speaker has read it. |
| `health.round.quarantineNoteClosed` | {count} animals in purchase-batch quarantine were not on this list: their batch's schedule vaccinates them. If this round gave a vaccine their schedule does not give (CCPP, HS), their release puts a catch-up round on the duty board. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అవి విడుదలైనప్పుడు ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. | New in hfu-02 (quarantine release joins open rounds); no native speaker has read it. |
| `health.round.quarantineNoteClosedOne` | {count} animal in purchase-batch quarantine was not on this list: its batch's schedule vaccinates it. If this round gave a vaccine its schedule does not give (CCPP, HS), its release puts a catch-up round on the duty board. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు. షెడ్యూల్‌లో లేని టీకా (CCPP, HS) ఈ రౌండ్‌లో వేసి ఉంటే, అది విడుదలైనప్పుడు ఒక క్యాచ్-అప్ రౌండ్ పనుల బోర్డులో వస్తుంది. | New in hfu-02 (quarantine release joins open rounds); no native speaker has read it. |
| `health.round.quarantineNoteLater` | {count} animals in purchase-batch quarantine are not on this list: their batch's 45-day schedule vaccinates them, and after release a later round lists them when a dose is due. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేకలు ఈ లిస్టులో లేవు: వాటికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు; విడుదలైన తర్వాత టీకా సమయం వచ్చినప్పుడు తర్వాతి రౌండ్ లిస్టులో అవి వస్తాయి. | New in hfu-02 (quarantine release joins open rounds); no native speaker has read it. |
| `health.round.quarantineNoteLaterOne` | {count} animal in purchase-batch quarantine is not on this list: its batch's 45-day schedule vaccinates it, and after release a later round lists it when a dose is due. | కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న {count} మేక ఈ లిస్టులో లేదు: దానికి బ్యాచ్ 45 రోజుల షెడ్యూల్ ప్రకారం టీకాలు వేస్తారు; విడుదలైన తర్వాత టీకా సమయం వచ్చినప్పుడు తర్వాతి రౌండ్ లిస్టులో అది వస్తుంది. | New in hfu-02 (quarantine release joins open rounds); no native speaker has read it. |
| `health.round.youngStockNote` | {count} animals are not on this round's list because the kids' and booster rounds vaccinate them: kids too young for this round, and animals due this vaccine in a kids' or booster round this month or next. Do not vaccinate them in this round, even if they share a pen with listed animals; vaccinate them when their own round lists them. | {count} మేకలు ఈ రౌండ్ లిస్టులో లేవు, ఎందుకంటే వాటికి మేక పిల్లల టీకా రౌండ్లలో, బూస్టర్ టీకా రౌండ్లలో వేస్తారు: ఈ రౌండ్‌కు ఇంకా వయసు రాని చిన్న పిల్లలు, ఈ నెల లేదా వచ్చే నెల పిల్లల రౌండ్‌లో గానీ బూస్టర్ రౌండ్‌లో గానీ ఈ టీకా పడాల్సిన మేకలు. లిస్టులో ఉన్న మేకలతో ఒకే దొడ్డిలో ఉన్నా, వాటికి ఈ రౌండ్‌లో టీకా వేయకండి; వాటి సొంత రౌండ్ లిస్టులో చూపినప్పుడే వేయండి. |  |
| `health.round.youngStockNoteOne` | {count} animal is not on this round's list because the kids' and booster rounds vaccinate it: a kid too young for this round, or an animal due this vaccine in a kids' or booster round this month or next. Do not vaccinate it in this round, even if it shares a pen with listed animals; vaccinate it when its own round lists it. | {count} మేక ఈ రౌండ్ లిస్టులో లేదు, ఎందుకంటే దానికి మేక పిల్లల టీకా రౌండ్‌లో గానీ బూస్టర్ టీకా రౌండ్‌లో గానీ వేస్తారు: ఈ రౌండ్‌కు ఇంకా వయసు రాని చిన్న పిల్ల, లేదా ఈ నెల లేదా వచ్చే నెల పిల్లల రౌండ్‌లో గానీ బూస్టర్ రౌండ్‌లో గానీ ఈ టీకా పడాల్సిన మేక. లిస్టులో ఉన్న మేకలతో ఒకే దొడ్డిలో ఉన్నా, దానికి ఈ రౌండ్‌లో టీకా వేయకండి; దాని సొంత రౌండ్ లిస్టులో చూపినప్పుడే వేయండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. |
| `health.round.youngStockNoteGap` | {count} kids under {age} months are not on this list. The kids' rounds give them {course}; {gap} waits for next year's round unless the vet adds it. Do not vaccinate them in this round. | {age} నెలల లోపు ఉన్న {count} మేక పిల్లలు ఈ లిస్టులో లేవు. వాటికి {course} మేక పిల్లల రౌండ్లలో వేస్తారు; పశువైద్యుడు చెబితే తప్ప {gap} వచ్చే ఏడాది రౌండ్ వరకు వేయరు. ఈ రౌండ్‌లో వాటికి టీకా వేయకండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. |
| `health.round.youngStockNoteGapOne` | {count} kid under {age} months is not on this list. The kids' rounds give it {course}; {gap} waits for next year's round unless the vet adds it. Do not vaccinate it in this round. | {age} నెలల లోపు ఉన్న {count} మేక పిల్ల ఈ లిస్టులో లేదు. దానికి {course} మేక పిల్లల రౌండ్లలో వేస్తారు; పశువైద్యుడు చెబితే తప్ప {gap} వచ్చే ఏడాది రౌండ్ వరకు వేయరు. ఈ రౌండ్‌లో దానికి టీకా వేయకండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. |
| `health.round.nothingToStart` | No animal can join this round yet: animals in purchase-batch quarantine follow their batch's schedule, and young kids follow the kids' vaccination rounds. | ఈ రౌండ్‌లో ఇంకా ఏ మేకనూ చేర్చలేం: కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉన్న మేకలకు బ్యాచ్ షెడ్యూల్ ప్రకారం, చిన్న పిల్లలకు మేక పిల్లల టీకా రౌండ్ల ప్రకారం టీకాలు వేస్తారు. |  |
| `health.round.bucket` | Bucket: {bucket} | దొడ్డి: {bucket} |  |
| `health.round.coveredEarlier` | Covered by an earlier dose: {components} | ముందే ఇచ్చిన మోతాదుతో పూర్తైనవి: {components} |  |
| `health.round.finishPendingChange` | Finish or clear the change to the round list before recording. | నమోదు చేసే ముందు రౌండ్ లిస్టులో చేసిన మార్పును పూర్తి చేయండి లేదా తీసివేయండి. | Changed in te-fu-01 from 'రికార్డ్ చేసే ముందు': recording is నమోదు everywhere else. |
| `health.round.alsoAskedBy` | Also on “{round}” for {component}: give it once, record it in either round. | {component} కోసం “{round}”లో కూడా ఉంది: ఒక్కసారే వేయండి, ఏ రౌండ్‌లోనైనా నమోదు చేయండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. |
| `health.round.alsoAskedByBatch` | Its batch's duty “{duty}” (due {date}) also gives {component}: give it once. A dose recorded here leaves this animal out of that duty. | దీని బ్యాచ్ పని “{duty}” ({date} న) కూడా {component} వేస్తుంది: ఒక్కసారే వేయండి. ఇక్కడ నమోదు చేస్తే, ఆ పనిలో ఈ మేకను వదిలేస్తారు. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.round.alsoAskedByBatchCombined` | Its batch's duty “{duty}” (due {date}) gives {component} together with Tetanus: ask the vet before giving {component} here. | దీని బ్యాచ్ పని “{duty}” ({date} న) {component} ను ధనుర్వాతం టీకాతో కలిపి వేస్తుంది: ఇక్కడ {component} వేసే ముందు పశువైద్యుడిని అడగండి. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.round.quarantineAddWarning` | {tag} is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD. If this round is still open when the batch is released, it joins by itself if its age allows; if the round closes first, a catch-up round asks for any CCPP or HS it gave. Add it now only if the vet orders a vaccine its schedule does not give. | {tag} కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉంది. దాని బ్యాచ్ షెడ్యూల్‌లో నులిపురుగుల మందు, PPR, చిటుకు రోగం (ET) + ధనుర్వాతం, మేకల మశూచి (గోట్ పాక్స్), గాలికుంటు (FMD) వేస్తారు. బ్యాచ్ విడుదలయ్యే నాటికి ఈ రౌండ్ ఇంకా తెరిచి ఉంటే, వయసు సరిపోతే ఇది ఇందులో తనంతట తానే చేరుతుంది; రౌండ్ ముందే ముగిస్తే, ఈ రౌండ్ వేసిన CCPP లేదా HS ను ఒక క్యాచ్-అప్ రౌండ్ అడుగుతుంది. షెడ్యూల్‌లో లేని టీకాను పశువైద్యుడు చెబితేనే ఇప్పుడు చేర్చండి. | Rewritten in hfu-13 (CCPP/HS catch-up for a released batch); no native speaker has read it. · Changed in te-fu-02: the schedule's list names the deworming (నులిపురుగుల మందు, was 'పురుగుల మందు'), ET and FMD as the duty titles do: 'చిటుకు రోగం (ET) + ధనుర్వాతం', 'గాలికుంటు (FMD)'. |
| `health.round.quarantineAddWarningLater` | {tag} is in purchase-batch quarantine. Its batch schedule gives deworming, PPR, ET + Tetanus, Goat Pox and FMD, and after release a later round lists it when a dose is due. Add it now only if the vet orders a vaccine its schedule does not give. | {tag} కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉంది. దాని బ్యాచ్ షెడ్యూల్‌లో నులిపురుగుల మందు, PPR, చిటుకు రోగం (ET) + ధనుర్వాతం, మేకల మశూచి (గోట్ పాక్స్), గాలికుంటు (FMD) వేస్తారు; విడుదలైన తర్వాత టీకా సమయం వచ్చినప్పుడు తర్వాతి రౌండ్ లిస్టులో ఇది వస్తుంది. షెడ్యూల్‌లో లేని టీకాను పశువైద్యుడు చెబితేనే ఇప్పుడు చేర్చండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. · Changed in te-fu-02: the schedule's list names the deworming (నులిపురుగుల మందు, was 'పురుగుల మందు'), ET and FMD as the duty titles do: 'చిటుకు రోగం (ET) + ధనుర్వాతం', 'గాలికుంటు (FMD)'. |
| `health.round.quarantineAddOverlap` | This round asks {components}, which its batch schedule also gives. | ఈ రౌండ్ అడిగే {components} ను దీని బ్యాచ్ షెడ్యూల్ కూడా వేస్తుంది. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.round.quarantineAddConfirm` | The vet ordered this dose during quarantine | క్వారంటైన్‌లో ఉండగానే ఈ మోతాదు వేయమని పశువైద్యుడు చెప్పారు | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. The vet is 'పశువైద్యుడు' here and 'వెట్' in the duty titles: see health.form.vetLabel. |

## 3. Pen treatments in sets

A pen treatment of more than 250 animals is reviewed and recorded in sets (health.form.chunk*, health.form.penSet*).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `health.form.chunkProgress` | Reviewing {count} of the {total} animals on this round's list in {bucket} that still need {component}. Record this set, then review the next one. | ఈ రౌండ్ లిస్టులో {bucket} దొడ్డిలో ఇంకా {component} ఇవ్వాల్సిన మేకలు {total}; ఈ విడతలో వాటిలో {count} మేకలు ఉన్నాయి. ఈ విడతను నమోదు చేసి, తర్వాత మిగతా మేకలను సమీక్షించండి. |  |
| `health.form.chunkProgressOpen` | Reviewing {count} of the animals on this round's list in {bucket} that still need {component}; more remain after this set. Record this set, then review the next one. | ఈ రౌండ్ లిస్టులో {bucket} దొడ్డిలో ఇంకా {component} ఇవ్వాల్సిన మేకల్లో {count} మేకలు ఈ విడతలో ఉన్నాయి; ఇవి కాకుండా ఇంకా మేకలు మిగిలి ఉన్నాయి. ఈ విడతను నమోదు చేసి, తర్వాత మిగతా మేకలను సమీక్షించండి. |  |
| `health.form.chunkRecordedNote` | Saved for {count} animals. More animals on this round's list in {bucket} still need {component}: review the next set. | {count} మేకలకు నమోదు సేవ్ అయింది. ఈ రౌండ్ లిస్టులో {bucket} దొడ్డిలో ఇంకా కొన్ని మేకలకు {component} ఇవ్వాలి: తర్వాతి విడతను సమీక్షించండి. |  |
| `health.form.chunkCostCleared` | The cost box is empty again: enter only the next set's cost, so the cost already saved is not booked twice. | ఖర్చు స్థలాన్ని ఖాళీ చేశాం: తర్వాతి విడతకు అయిన ఖర్చు మాత్రమే రాయండి; లేకపోతే ఇప్పటికే సేవ్ అయిన ఖర్చు రెండుసార్లు లెక్కలో పడుతుంది. |  |
| `health.form.penSetProgress` | Reviewing {count} of the {total} animals in {bucket} not yet recorded for {product} on {date}. Record this set, then review the next one. | {bucket} దొడ్డిలో {date} న ఇంకా {product} నమోదు కాని {total} మేకల్లో {count} మేకలు ఈ విడతలో ఉన్నాయి. ఈ విడతను నమోదు చేసి, తర్వాత మిగతా మేకలను సమీక్షించండి. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.penSetProgressOpen` | Reviewing {count} of the animals in {bucket} not yet recorded for {product} on {date}; more remain after this set. | {bucket} దొడ్డిలో {date} న ఇంకా {product} నమోదు కాని మేకల్లో {count} మేకలు ఈ విడతలో ఉన్నాయి; ఇంకా మేకలు మిగిలి ఉన్నాయి. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.penSetRecordedNote` | Saved for {count} animals. More animals in {bucket} are not yet recorded for {product}: review the next set. | {count} మేకలకు నమోదు సేవ్ అయింది. {bucket} దొడ్డిలో ఇంకా కొన్ని మేకలకు {product} నమోదు కాలేదు: తర్వాతి విడతను సమీక్షించండి. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |

## 4. Voiding a health record

Voiding a wrong health record (health.void.*).

No keys yet. They join this section when a change adds them.

## 5. Health and duty refusals

What the worker reads when the server refuses a health record, a herd-round change or a duty action (serverErrors.*).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `serverErrors.quarantineRoundAddition` | This animal is in purchase-batch quarantine. Tick the confirmation to add it anyway. | ఈ మేక కొనుగోలు బ్యాచ్ క్వారంటైన్‌లో ఉంది. అయినా చేర్చాలంటే నిర్ధారణ పెట్టెను టిక్ చేయండి. | New in hfu-04 (round cohort editor, double-dose marker); no native speaker has read it. |
| `serverErrors.nothingLeftToRecord` | Every animal of this batch already had this dose, so nothing new is recorded. Leave the cost and the suspected-disease box empty. | ఈ బ్యాచ్‌లోని ప్రతి మేకకు ఇప్పటికే ఈ మోతాదు వేశారు, కాబట్టి కొత్తగా ఏమీ నమోదు కాదు. ఖర్చు, అనుమానిత వ్యాధి పెట్టె ఖాళీగా వదలండి. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `serverErrors.sameDayRepeat` | Some of these animals already have this product recorded for this date. Review the pen again. | ఈ మేకల్లో కొన్నింటికి ఈ తేదీన ఈ మందు ఇప్పటికే నమోదైంది. దొడ్డిలో మేకలను మళ్లీ సమీక్షించండి. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `serverErrors.nextDueShortGap` | The next-due date is very close to this dose. Check it, and tick the confirmation if the vet set it. | తదుపరి తేదీ ఈ మోతాదుకు చాలా దగ్గరగా ఉంది. తేదీని సరిచూడండి; పశువైద్యుడే చెప్పి ఉంటే నిర్ధారణను టిక్ చేయండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `serverErrors.healthBeforePurchase` | This date is before the animal was bought. For a dose the seller gave, tick 'Given before this animal was bought'. | ఈ తేదీ మేకను కొన్న తేదీ కంటే ముందుది. అమ్మకందారు వేసిన మోతాదు అయితే 'ఈ మేకను కొనక ముందే వేశారు' ను టిక్ చేయండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `serverErrors.healthBeforePurchaseOther` | This date is before an animal here was bought. Only a vaccine or deworming dose the seller gave can be dated before the purchase: record it for that one animal with 'Given before this animal was bought' ticked. | ఈ తేదీ ఇక్కడి ఒక మేకను కొన్న తేదీ కంటే ముందుది. అమ్మకందారు వేసిన టీకా లేదా నులిపురుగుల మందు మోతాదుకే కొన్న తేదీ కంటే ముందు తేదీ వేయవచ్చు: ఆ ఒక్క మేకకే, 'ఈ మేకను కొనక ముందే వేశారు' ను టిక్ చేసి నమోదు చేయండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. · Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `serverErrors.notAssigned` | This duty is not assigned to you. | ఈ పని మీకు కేటాయించలేదు. |  |
| `serverErrors.taskNotPending` | This duty is already closed. | ఈ పని ఇప్పటికే మూసివేయబడింది. |  |
| `serverErrors.useLinkedForm` | Close this duty through its linked form. | ఈ పనిని మూసివేయాలంటే దాని వివరాలు నమోదు చేయండి. |  |
| `serverErrors.notDueYet` | This duty is not due yet. | ఈ పని గడువు ఇంకా రాలేదు. |  |
| `serverErrors.weighingNeedsWeights` | Record the weights first: open each animal and use Record weight. If the round cannot be done, skip it with a reason. | ముందు బరువులు నమోదు చేయండి: ప్రతి మేక పేజీ తెరిచి "బరువు నమోదు చేయండి" వాడండి. రౌండ్ చేయలేకపోతే, కారణం రాసి వదిలేయండి. |  |
| `serverErrors.alreadyTerminal` | This animal is already sold, dead or culled — refresh the board. | ఈ జంతువు ఇప్పటికే అమ్ముడైంది, చనిపోయింది లేదా తీసివేయబడింది — బోర్డును రిఫ్రెష్ చేయండి. |  |

## 6. Kidding history

The recent-kiddings table and its facts (kidding.history.*).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `kidding.history.title` | Recent {parturitions} | ఇటీవలి {parturitions} |  |
| `kidding.history.description` | Latest recorded {parturitions} with ease and {youngPlural} outcomes. | ప్రసవ సుగమత మరియు {youngPlural} ఫలితాలతో తాజాగా నమోదైన {parturitions}. |  |
| `kidding.history.emptyTitle` | No {parturitions} recorded yet. | ఇంకా {parturitions} నమోదు కాలేదు. |  |
| `kidding.history.emptyDescription` | Record a {parturition} from the upcoming list once a {female} delivers. | {female} ప్రసవించిన తర్వాత రాబోయే జాబితా నుండి {parturition} నమోదు చేయండి. |  |
| `kidding.history.tableDate` | Date | తేదీ |  |
| `kidding.history.paginationLabel` | {parturition} records | {parturition} నమోదులు |  |
| `kidding.history.parityFact` | parity {value} | పారిటీ {value} |  |
| `kidding.history.placentaYes` | placenta passed | మాయ పడింది |  |
| `kidding.history.placentaNo` | placenta not passed | మాయ పడలేదు |  |
| `kidding.history.mastitisFact` | mastitis suspected | పొదుగు వాపు (మాస్టైటిస్) అనుమానం |  |
| `kidding.history.colostrumYes` | colostrum within 2 h: yes | 2 గంటల్లో జున్ను పాలు తాగింది | Changed in te-fu-01: the fact is colostrum within 2 h of birth (colostrum_within_2h). తాగింది / తాగలేదు says whether the kid drank it; do not change it to 'జున్ను పాలు ఇవ్వలేదు' (frontend-06, fe-i18n-telugu-15). |
| `kidding.history.colostrumNo` | colostrum within 2 h: no | 2 గంటల్లో జున్ను పాలు తాగలేదు | Changed in te-fu-01, with colostrumYes: a kid fed colostrum after 2 h is a 'no'. |
| `kidding.history.navelYes` | navel dipped yes | బొడ్డు తాడు అయోడిన్‌లో ముంచారు | The dip word ముంచ (frontend-03 glossary), as in kidding.dialog.navelLabel (section 9): confirm the crew says ముంచడం for dipping the navel cord in iodine. |
| `kidding.history.navelNo` | navel dipped no | బొడ్డు తాడు అయోడిన్‌లో ముంచలేదు | The dip word ముంచ (frontend-03 glossary), as in kidding.dialog.navelLabel (section 9): confirm the crew says ముంచడం for dipping the navel cord in iodine. |
| `kidding.history.damRejected` | dam rejected | తల్లి తిరస్కరించింది |  |

## 7. Duty categories

The category chip on every duty and the duty filter (enum-labels.ts, taskCategory).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `taskCategory.VACCINE` | Vaccination | టీకా |  |
| `taskCategory.DEWORMING` | Deworming | నులిపురుగుల మందు | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. The health form's event type (eventType.DEWORMING) says the same. If the crew word test picks నట్టల మందు, change TE_CORE_TERMS.deworm and every deworming row together. |
| `taskCategory.ULTRASOUND` | Ultrasound | అల్ట్రాసౌండ్ |  |
| `taskCategory.KIDDING_DUE` | Birth due | పిల్లల పుట్టుక | 'పిల్లల పుట్టుక' (the kids' birth) for 'Birth due', while the nav (nav.kidding), the kidding page and the kidding_due title say ప్రసవం. Pick one word and change them together (te-fu-02). |
| `taskCategory.WEANING` | Weaning | పాలు మాన్పించడం |  |
| `taskCategory.BUCKET_MOVE` | Bucket move | దొడ్డి మార్పు |  |
| `taskCategory.QUARANTINE` | Quarantine | క్వారంటైన్ |  |
| `taskCategory.FEED` | Feeding | మేత |  |
| `taskCategory.CLEANING` | Cleaning | శుభ్రం చేయడం |  |
| `taskCategory.OTHER` | Other | ఇతర |  |
| `taskCategory.KIDDING_WATCH` | Kidding watch | పిల్లల కోసం గమనింపు | Pairs with the kidding_watch headings 'పిల్లల గమనింపు' and the owner's overview 'కిడ్డింగ్ వాచ్' (owner.overview.watch). Option: 'ఈత గమనింపు' for all; change them together. |
| `taskCategory.BIRTHING_KIT` | Birthing kit check | జనన కిట్ సరిచూడటం |  |
| `taskCategory.HEALTH_CHECK` | Health check | ఆరోగ్య పరీక్ష |  |
| `taskCategory.HEAT_WATCH` | Heat watch | ఎద గమనింపు |  |
| `taskCategory.HOOF_TRIMMING` | Hoof trimming | గిట్టల కత్తిరింపు |  |
| `taskCategory.SPRAYING` | Spraying | మందు పిచికలు | పిచికలు are sparrows; spraying is పిచికారీ (fe-i18n-telugu-13, frontend-06). |
| `taskCategory.DISINFECTION` | Disinfection | వ్యాధి నివారణ శుభ్రం | The duty titles say క్రిమిసంహారం for disinfect; this chip says 'disease-prevention cleaning' (frontend-06). |
| `taskCategory.WEIGHING` | Weighing | బరువు చూడటం |  |
| `taskCategory.FAMACHA` | FAMACHA scoring | ఫామాచా స్కోరింగ్ |  |
| `taskCategory.REBREED` | Re-breed | తిరిగి సంతానం | 'Again offspring', not 'breed again' (fe-i18n-telugu-13, frontend-06). |
| `taskCategory.BUCK_ROTATION` | Buck rotation | మగ మేక మార్పు |  |
| `taskCategory.INSURANCE` | Insurance | భీమా | Insurance is spelled బీమా in other values (fe-i18n-telugu-15). |
| `taskCategory.WATER` | Water trough | నీటి తొట్టె |  |
| `taskCategory.FEED_REORDER` | Feed stock | మేత నిల్వ |  |

## 8. Mortality causes

The coded cause of death a manager picks when an animal dies (enum-labels.ts, mortalityCause).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `mortalityCause.PNEUMONIA` | Pneumonia | న్యుమోనియా |  |
| `mortalityCause.DIARRHOEA` | Diarrhoea | విరేచనాలు |  |
| `mortalityCause.COLIBACILLOSIS` | Colibacillosis | కోలిబాసిలోసిస్ |  |
| `mortalityCause.ENTEROTOXAEMIA` | Enterotoxaemia | ఎంటరోటాక్సీమియా | The vaccine programme calls it చిటుకు రోగం (ET). |
| `mortalityCause.PPR_SUSPECTED` | PPR (suspected) | PPR (అనుమానం) |  |
| `mortalityCause.FMD_SUSPECTED` | FMD (suspected) | FMD (అనుమానం) |  |
| `mortalityCause.GOAT_POX_SUSPECTED` | Goat pox (suspected) | మేక మచ్చలు (అనుమానం) | 'Goat spots': the duty titles say మేకల మశూచి (fe-i18n-telugu-13, frontend-06). |
| `mortalityCause.PARASITISM` | Parasitism | పరాన్నజీవులు |  |
| `mortalityCause.COCCIDIOSIS` | Coccidiosis | కొక్సిడియోసిస్ | Spelled కాక్సిడియోసిస్ in the kids' coccidiosis duty. |
| `mortalityCause.NUTRITIONAL` | Nutritional | పోషక లోపం |  |
| `mortalityCause.HEAT_STRESS` | Heat stress | వేడి ఒత్తిడి |  |
| `mortalityCause.PREDATION` | Predation | సంహారం | Reads as slaughter; the cause is an attack by dogs or wild animals (fe-i18n-telugu-13, frontend-06). |
| `mortalityCause.ACCIDENT` | Accident | ప్రమాదం |  |
| `mortalityCause.DYSTOCIA` | Dystocia | కష్టపడిన ప్రసవం | Awkward; fe-i18n-telugu-13 proposes 'కష్ట ప్రసవం' (frontend-06). |
| `mortalityCause.OLD_AGE` | Old age | ముసలితనం |  |
| `mortalityCause.OTHER` | Other | ఇతర |  |
| `mortalityCause.UNKNOWN` | Unknown | తెలియదు |  |

## 9. Other keys

Strings outside the sections above that a cluster added or changed (NATIVE_REVIEW_EXTRA_KEYS in frontend/src/lib/i18n/review-packet.ts).

| Key | English | Telugu | Flag |
| --- | --- | --- | --- |
| `health.log.batchTarget` | Batch #{id} | బ్యాచ్ #{id} |  |
| `purchases.detail.title` | Batch #{id} | బ్యాచ్ #{id} |  |
| `picker.batch.optionLabel` | Batch #{id} — {count} active in quarantine | బ్యాచ్ #{id} — క్వారంటైన్‌లో {count} యాక్టివ్ |  |
| `health.form.vetLabel` | Vet | వెట్ (పశు వైద్యుడు) | The vet is 'వెట్' here and in the duty titles, 'పశువైద్యుడు' in the herd-round and health-form warnings (hfu-04, hfu-16, hfu-17). Pick one word. |
| `health.toast.chunkRecorded` | Health event recorded for {count} animals. More listed animals in this pen still need it. | {count} మేకల కోసం ఆరోగ్య నమోదు సేవ్ అయింది. ఈ దొడ్డిలో లిస్టులోని ఇంకా కొన్ని మేకలకు ఇవ్వాల్సి ఉంది. |  |
| `health.form.alreadyRecordedLeftOut` | {count} animals here already have {product} recorded for {date} and are left out. | ఇక్కడ {count} మేకలకు {date} న {product} ఇప్పటికే నమోదైంది; వాటిని ఈ లిస్టులో చేర్చలేదు. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.alreadyRecordedLeftOutOne` | {count} animal here already has {product} recorded for {date} and is left out. | ఇక్కడ {count} మేకకు {date} న {product} ఇప్పటికే నమోదైంది; దాన్ని ఈ లిస్టులో చేర్చలేదు. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.alreadyRecordedLeftOutOpen` | Animals here that already have {product} recorded for {date} are left out. | ఇక్కడ {date} న {product} ఇప్పటికే నమోదైన మేకలను ఈ లిస్టులో చేర్చలేదు. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.includeSameDayRepeats` | Include them: this is a second dose the same day | వాటినీ చేర్చండి: ఇది అదే రోజు రెండో మోతాదు | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.validation.productForPenSets` | Enter the product name: a pen of more than 250 animals is recorded in sets, and the product is how the sets are tracked. | మందు పేరు రాయండి: 250 కంటే ఎక్కువ మేకలు ఉన్న దొడ్డిలో నమోదును విడతలుగా చేస్తారు, విడతలను మందు పేరుతోనే గుర్తిస్తారు. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.validation.repeatPenTooLarge` | A second dose the same day can be recorded for at most 250 animals of a pen at once, and this pen has more. Record the second dose one animal at a time (Single animal). | అదే రోజు రెండో మోతాదును ఒక దొడ్డిలో ఒకేసారి 250 మేకలకు మాత్రమే నమోదు చేయవచ్చు; ఈ దొడ్డిలో అంతకంటే ఎక్కువ మేకలు ఉన్నాయి. రెండో మోతాదును ఒక్కో మేకకు విడిగా (ఒకే మేక) నమోదు చేయండి. | New in hfu-10 (pen treatments in sets); no native speaker has read it. |
| `health.form.nextDueShortWarning` | The vet's next-due date is only {days} days after this dose. The booster round lists the animal from a week before that date. Check the date before saving. | పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత {days} రోజులకే ఉంది. ఆ తేదీకి వారం ముందు నుంచే బూస్టర్ రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది. సేవ్ చేసే ముందు తేదీని సరిచూడండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.nextDueShortWarningOne` | The vet's next-due date is only 1 day after this dose. The booster round lists the animal from a week before that date. Check the date before saving. | పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత ఒక్క రోజుకే ఉంది. ఆ తేదీకి వారం ముందు నుంచే బూస్టర్ రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది. సేవ్ చేసే ముందు తేదీని సరిచూడండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.nextDueShortWarningRepeat` | The vet's next-due date is only {days} days after this dose. From that date the herd rounds ask for this dose again. Check the date before saving. | పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత {days} రోజులకే ఉంది. ఆ తేదీ నుంచే మంద రౌండ్లు ఈ మోతాదును మళ్లీ అడుగుతాయి. సేవ్ చేసే ముందు తేదీని సరిచూడండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.nextDueShortWarningRepeatOne` | The vet's next-due date is only 1 day after this dose. From that date the herd rounds ask for this dose again. Check the date before saving. | పశువైద్యుడు ఇచ్చిన తదుపరి తేదీ ఈ మోతాదు తర్వాత ఒక్క రోజుకే ఉంది. ఆ తేదీ నుంచే మంద రౌండ్లు ఈ మోతాదును మళ్లీ అడుగుతాయి. సేవ్ చేసే ముందు తేదీని సరిచూడండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.nextDueShortConfirm` | The vet set this date | ఈ తేదీని పశువైద్యుడే చెప్పారు | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.givenBeforePurchase` | Given before this animal was bought (seller's record) | ఈ మేకను కొనక ముందే వేశారు (అమ్మకందారు రికార్డు) | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. 'అమ్మకందారు రికార్డు' (the seller's record): a record is నమోదు elsewhere, but this is the seller's own card, so రికార్డు may be right. |
| `health.form.givenBeforePurchaseHint` | Use this only for a dose the seller's card or the vet confirms, and write the source in the notes. It counts as a real dose: the rounds will not ask for it again. | అమ్మకందారు కార్డు లేదా పశువైద్యుడు నిర్ధారించిన మోతాదుకే దీన్ని వాడండి, ఆధారాన్ని గమనికలో రాయండి. ఇది నిజమైన మోతాదుగా లెక్కకు వస్తుంది: రౌండ్లు దాన్ని మళ్లీ అడగవు. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.validation.beforePurchaseOnlyDose` | A dose given before purchase is saved without a cost, a withdrawal date or a suspected-disease report. Clear those, or untick the box. | కొనక ముందు వేసిన మోతాదును ఖర్చు, మందు అవశేష కాలం తేదీ, అనుమానిత వ్యాధి నమోదు లేకుండానే సేవ్ చేస్తాం. వాటిని తీసేయండి, లేదా పెట్టెలో టిక్ తీసేయండి. | New in hfu-16 (vet next-due date, seller's dose); no native speaker has read it. |
| `health.form.alreadyDosedLeftOut` | {tag} already had {component} on {date}: left out of this record. | {tag} కు {date} న ఇప్పటికే {component} వేశారు: ఈ నమోదులో చేర్చలేదు. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.form.alreadyDosedMarked` | {tag} already had {component} on {date}; this duty also gives Tetanus. Ask the vet before dosing it. | {tag} కు {date} న ఇప్పటికే {component} వేశారు; ఈ పని ధనుర్వాతం టీకా కూడా వేస్తుంది. వేసే ముందు పశువైద్యుడిని అడగండి. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.form.alreadyDosedAll` | Every animal of this batch already had {component}. Confirming closes this duty without a new record; leave the cost empty. | ఈ బ్యాచ్‌లోని ప్రతి మేకకు ఇప్పటికే {component} వేశారు. నిర్ధారిస్తే కొత్త నమోదు లేకుండానే ఈ పని ముగుస్తుంది; ఖర్చు ఖాళీగా వదలండి. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.form.closeDutyAlreadyDosed` | Close this duty | ఈ పనిని ముగించండి | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `health.toast.dutyClosedAlreadyDosed` | Duty closed: every animal already had the dose. | పని ముగిసింది: ప్రతి మేకకు ఇప్పటికే ఈ మోతాదు వేశారు. | New in hfu-17 (batch duty already dosed); no native speaker has read it. |
| `purchases.dialog.createAnimalsHint` | Animal stubs and the 45-day, 11-step quarantine protocol (arrival inspection → rest/electrolytes → deworm → liver tonic+AD3E → PPR → ET+TT → Goat Pox → FMD → day-13 fecal → day-30 fecal recheck → day-45 footbath/release) will be auto-created.  | మేక స్టబ్‌లు మరియు 45-రోజుల, 11-దశల క్వారంటైన్ ప్రోటోకాల్ (రాక తనిఖీ → విశ్రాంతి/ఎలక్ట్రోలైట్లు → నులిపురుగుల మందు → లివర్ టానిక్+AD3E → PPR → ET+TT → మేకల మశూచి → FMD → 13వ రోజు మల పరీక్ష → 30వ రోజు మల పరీక్ష → 45వ రోజు పాద స్నానం/విడుదల) ఆటోమేటిక్‌గా సృష్టించబడతాయి.  | Changed in te-fu-01 from 'మేక మచ్చలు' (goat spots) to the duty titles' మేకల మశూచి. · Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `pagination.records` | records | నమోదులు | Changed in te-fu-01 from 'రికార్డ్‌లు'. |
| `breeding.ultrasoundRedirect.description` | Opening the ultrasound check for this breeding record… | ఈ సంతానోత్పత్తి నమోదు కోసం అల్ట్రాసౌండ్ తనిఖీ తెరుచుకుంటోంది… | Changed in te-fu-01 from 'బ్రీడింగ్ రికార్డ్'. |
| `simulation.event.class.femaleWeaner` | Female weaner | పాలు మానిన ఆడ పిల్ల | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `simulation.event.class.maleWeaner` | Male weaner | పాలు మానిన మగ పిల్ల | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `simulation.token.weaner` | Weaner | పాలు మానిన పిల్ల | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `simulation.token.weaners` | Weaners | పాలు మానిన పిల్లలు | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `simulation.token.weaning` | Weaning | పాలు మాన్పించడం | Changed in te-fu-01 from 'పాల విడిచడం', to the weaning duty's word. |
| `planner.stage.femaleWeaners` | F weaners | పాలు మానిన ఆడ పిల్లలు | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `planner.stage.maleWeaners` | M weaners | పాలు మానిన మగ పిల్లలు | Changed in te-fu-01 from 'పాలవిడిచిన మేక(లు)': a weaner is a weaned kid, పాలు మానిన పిల్ల. |
| `kidding.dialog.navelLabel` | {young} {index} navel dipped (7% iodine) | {young} {index} బొడ్డు తాడును 7% అయోడిన్‌లో ముంచారా? | Changed in te-fu-02 from 'ముంచారు' (they dipped it), which read as a statement that the dip was done, to the question 'ముంచారా?' over the yes / no / not-recorded choice. Dip is the glossary's ముంచ, as in kidding.history.navelYes and navelNo. |
| `owner.overview.watch` | Kidding watch | కిడ్డింగ్ వాచ్ | 'కిడ్డింగ్ వాచ్' transliterates 'Kidding watch' on the owner's overview, while the duty titles say 'పిల్లల గమనింపు' (kidding_watch, kidding_watch_due) and the chip 'పిల్లల కోసం గమనింపు' (taskCategory.KIDDING_WATCH). Change all of them together (te-fu-02). |
| `owner.overview.description` | Worst first: overdue duties, today's progress, kidding watch, holds and screening flags. | ఆలస్యమైన పనులు, ఈరోజు పురోగతి, కిడ్డింగ్ వాచ్, హోల్డ్‌లు, స్క్రీనింగ్ ఫ్లాగ్‌లు — ముఖ్యమైనవి ముందు. | 'కిడ్డింగ్ వాచ్' transliterates 'Kidding watch' on the owner's overview, while the duty titles say 'పిల్లల గమనింపు' (kidding_watch, kidding_watch_due) and the chip 'పిల్లల కోసం గమనింపు' (taskCategory.KIDDING_WATCH). Change all of them together (te-fu-02). |
| `tasks.form.animalHelp` | Link vaccine or deworming duties to an animal to open the matching health form. Unlinked duties remain ordinary checklists. | టీకా లేదా నులిపురుగుల మందు పనులను మేకకు లింక్ చేస్తే, ఆ పని నుంచే టీకా లేదా నులిపురుగుల మందు నమోదు చేయవచ్చు. లింక్ చేయని పనులు మామూలు చెక్‌లిస్టులే. | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `health.page.description` | Vaccinations, deworming and treatments across the herd. | మందలోని టీకాలు, నులిపురుగుల మందులు మరియు చికిత్సలు. | Changed in te-fu-02 from 'నులిపురుగు మందులు' to the glossary's one form, నులిపురుగుల మందులు. |
| `health.log.emptyDescription` | Recorded vaccinations, deworming and treatments will appear here. | నమోదు చేసిన టీకాలు, నులిపురుగుల మందులు మరియు చికిత్సలు ఇక్కడ కనిపిస్తాయి. | Changed in te-fu-02 from 'నులిపురుగు మందులు' to the glossary's one form, నులిపురుగుల మందులు. |
| `animalDetail.healthEvents.emptyDescription` | Treatments, vaccines and dewormings will appear here. | చికిత్సలు, టీకాలు మరియు నులిపురుగుల మందులు ఇక్కడ కనిపిస్తాయి. | Changed in te-fu-02 from 'నులిపురుగు మందులు' to the glossary's one form, నులిపురుగుల మందులు. |
| `purchases.form.historyHint` | Vaccinations and deworming the seller reports for the source herd. | మూల మందకు అమ్మకందారు నివేదించిన టీకాలు మరియు నులిపురుగుల మందులు. | Changed in te-fu-02 from 'పురుగుల మందు', everyday Telugu for insecticide (the crew also sprays Butox), to the glossary's deworming word నులిపురుగుల మందు. |
| `simulation.help.field.costs.vet_per_animal_per_year` | Veterinary cost per animal per year (₹) — retainer, vaccines, dewormers. 2025-26 private-practice rates run ₹400–600/head. | ప్రతి జంతువుకు సంవత్సరానికి పశువైద్యం, టీకాలు, నులిపురుగుల మందుల ఖర్చు (₹). 2025–26 ప్రైవేటు సేవలకు ₹400–600 ఒక నమూనా; మీ ఫారం ఖర్చుతో సరిచూడండి. | Changed in te-fu-02 from 'పురుగుమందుల' (pesticides) to the glossary's deworming word: the English says dewormers. |
| `screening.check.description` | Walk the pens: pick a bucket, take photos of its goats, upload each as you go. Finish to send everything to screening. | ఒక్కో దొడ్డి దగ్గరికి వెళ్లండి: దొడ్డి ఎంచుకుని, అందులోని మేకల ఫోటోలు తీసి, ప్రతిదానిని వెంటనే అప్‌లోడ్ చేయండి. పూర్తయిన తర్వాత అన్నీ స్క్రీనింగ్‌కు వెళ్తాయి. | Changed in te-fu-02 from 'ఒక్కో దొడ్డికి వెళ్లండి', which can be heard as 'go to the toilet'. The crew word test reads it aloud (gate step 1). |
| `animals.validation.workflowBuckets` | Pregnancy, delivery and recovery buckets require their linked workflow records | గర్భం, ప్రసూతి మరియు కోలుకునే దశ దొడ్లకు వాటి అనుబంధ వర్క్‌ఫ్లో రికార్డులు అవసరం | Changed in te-fu-02 from 'రికవరీ' to the RECOVERY pen's own label, కోలుకునే దశ. 'వర్క్‌ఫ్లో రికార్డులు' is still English. |
| `finance.loading` | Loading finance… | ఆర్థికం లోడ్ అవుతోంది… | Changed in te-fu-02 from 'ఫైనాన్స్' to the page title's word, ఆర్థికం. |
| `finance.loadFailed` | Could not load finance. | ఆర్థికం లోడ్ కాలేదు. | Changed in te-fu-02 from 'ఫైనాన్స్' to the page title's word, ఆర్థికం. |
| `finance.retry` | Retry finance | ఆర్థికం మళ్లీ ప్రయత్నించు | Changed in te-fu-02 from 'ఫైనాన్స్' to the page title's word, ఆర్థికం. |
| `simulation.help.field.sales.festival_hold_months` | Males whose sale age falls this many months BEFORE a festival month are held (still growing, eating and mortal) and sold in the festival month at the festival price — Telangana herds finish into Bakrid. 0 = sell every male the month he finishes. | అమ్మకం వయస్సు పండుగ నెలకు ఇన్ని నెలల ముందు వచ్చే మగ పిల్లలను పండుగ వరకు ఉంచి (అవి ఇంకా పెరుగుతాయి, మేత తింటాయి, మరణాల ప్రభావానికి లోనవుతాయి), పండుగ నెలలో పండుగ ధరకు అమ్ముతారు — తెలంగాణలో మందలను బక్రీద్‌కు సిద్ధం చేస్తారు. 0 అంటే ప్రతి మగ పిల్లను సిద్ధమైన నెలలోనే అమ్మడం. | Changed in te-fu-02: adds what the English says and the Telugu dropped, the festival price (పండుగ ధరకు) and that Telangana herds are readied for Bakrid. |
| `breeding.form.dateAsOfHint` | Pick this date first: the lists below are checked on it, so a {noun} sold, culled or dead since can still be picked for a service before he left the herd. | ముందుగా ఈ తేదీని ఎంచుకోండి: కింది జాబితాలు ఆ రోజు ప్రకారం చూపిస్తాం, కాబట్టి తర్వాత అమ్మిన, తొలగించిన లేదా చనిపోయిన {noun}ను అది మంద నుండి వెళ్లిపోక ముందు జరిగిన సంతానోత్పత్తికి ఎంచుకోవచ్చు. | New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft. |
| `breeding.form.chooseMaleTitleOnDate` | Choose a {noun} who was in the herd on {date} | {date}న మందలో ఉన్న {noun}ను ఎంచుకోండి | New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft. |
| `breeding.form.departedBuckCleared` | The {noun} you picked had left the herd by this date, so he was taken off. Pick the {noun} who served on this date. | మీరు ఎంచుకున్న {noun} ఈ తేదీ నాటికే మంద నుండి వెళ్లిపోయింది, అందుకే దాన్ని తీసేశాం. ఈ తేదీన సంతానోత్పత్తికి వాడిన {noun}ను ఎంచుకోండి. | New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft. |
| `picker.candidates.departedSuffix` |  — left the herd {date} |  — {date}న మంద నుండి వెళ్లిపోయింది | New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft. |
| `serverErrors.sireLeftHerd` | {tag} left the herd on {date}. Only services dated before that day can be recorded for him: check the breeding date, or pick the buck who served. | {tag} {date}న మంద నుండి వెళ్లిపోయింది. ఆ రోజు కంటే ముందు తేదీ ఉన్న సంతానోత్పత్తులు మాత్రమే దాని పేరు మీద నమోదు చేయవచ్చు: సంతానోత్పత్తి తేదీ సరిచూడండి, లేదా సంతానోత్పత్తికి వాడిన మగ మేకను ఎంచుకోండి. | New in breeding-02 (late-entered services by a buck sold, culled or dead since); no native speaker has read it. 'మంద నుండి వెళ్లిపోయింది' (left the herd) follows health.round.targetLeft. |
| `breeding.sire.semenNotRecorded` | Semen {noun} not recorded | వీర్యం ఇచ్చిన {noun} పేరు నమోదు కాలేదు | New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an off-farm buck); no native speaker has read it. 'వీర్యం ఇచ్చిన మగ మేక' (the buck that gave the semen) names the sire of an AI straw; the form's label breeding.form.semenSireLabel says 'వీర్యం మగ మేక'. |
| `breeding.sire.notRecorded` | not recorded | నమోదు కాలేదు | New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an off-farm buck); no native speaker has read it. |
| `breeding.sire.offFarm` | Off-farm {noun} | బయటి {noun} | New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an off-farm buck); no native speaker has read it. 'బయటి మగ మేక' (an outside buck): a seller's or a neighbour's buck, not one of the farm's own. Give the crew's word if they say it differently. |
| `breeding.sire.offFarmPhrase` | an off-farm {noun} | బయటి {noun} | New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an off-farm buck); no native speaker has read it. It fills {buck} in breeding.ultrasound.description, so the sentence reads '{date} న బయటి మగ మేకతో సంభోగం'. |
| `breeding.ultrasound.descriptionSemen` | {female} {doeTag} · {method} on {date} · semen {noun}: {sire} | {female} {doeTag} · {date} న {method} · వీర్యం ఇచ్చిన {noun}: {sire} | New in breeding-09 (a breeding record with no herd buck: a legacy AI service or an off-farm buck); no native speaker has read it. {method} is the method label (enum method), which stays 'AI' / 'AI (సెక్స్డ్)' in English letters: confirm the crew reads AI, or give their word for artificial insemination. |
| `breeding.sire.offFarmNamed` | Off-farm {noun}: {note} | బయటి {noun}: {note} |  |
| `kidding.dialog.estimatedWindow` | Her service date is an estimate, so the kidding can be dated from her pregnancy confirmation ({from}) up to {to}. | దీని సంభోగం తేదీ అంచనా మాత్రమే, కాబట్టి ప్రసవ తేదీ గర్భం నిర్ధారించిన రోజు ({from}) నుండి {to} వరకు ఉండొచ్చు. |  |
| `animalDetail.breeding.recordPregnancy` | Record pregnancy (bought pregnant / off-farm buck) | గర్భం నమోదు (చూడితో కొన్నది / బయటి మగ మేక) |  |
| `breeding.pregnancy.open` | Bought pregnant / off-farm buck | చూడితో కొన్న మేక / బయటి మగ మేక |  |
| `breeding.pregnancy.title` | Record a pregnancy from an off-farm or unrecorded service | బయటి మగ మేక లేదా నమోదు కాని సంభోగం వల్ల వచ్చిన గర్భం నమోదు చేయండి |  |
| `breeding.pregnancy.description` | For a doe bought already pregnant, or covered by the seller's or a neighbour's buck. She is recorded pregnant from an estimated service date, and her pre-kidding duties start from today. | సంతలో చూడితో కొన్న ఆడ మేకకు, లేదా అమ్మినవారి / పక్కవారి మగ మేకతో సంభోగం అయిన ఆడ మేకకు. అంచనా సంభోగం తేదీ నుండి గర్భం నమోదు అవుతుంది; ప్రసవానికి ముందు చేయాల్సిన పనులు ఈరోజు నుండి మొదలవుతాయి. |  |
| `breeding.pregnancy.doeLabel` | {noun} \* | {noun} \* |  |
| `breeding.pregnancy.doeTitle` | Choose the pregnant {noun} | చూడి {noun}ను ఎంచుకోండి |  |
| `breeding.pregnancy.prefillIneligible` | {tag} cannot be recorded pregnant now: this {noun} already has an open service or pregnancy, or is in a pen the record cannot start from. Choose another. | {tag}కు ఇప్పుడు గర్భం నమోదు చేయలేం: ఈ {noun}కు ఇప్పటికే ముగియని సంభోగం లేదా గర్భం ఉంది, లేదా ఈ నమోదు మొదలుపెట్టలేని దొడ్డిలో ఉంది. వేరేది ఎంచుకోండి. |  |
| `breeding.pregnancy.confirmedOnLabel` | Pregnancy confirmed on \* | గర్భం నిర్ధారించిన తేదీ \* |  |
| `breeding.pregnancy.confirmedOnHint` | The day she was found pregnant: the scan, or the vet's or seller's word checked when she arrived. Not before she was bought. | చూడి అని తెలిసిన రోజు: స్కాన్ చేసిన రోజు, లేదా మేక వచ్చినప్పుడు పశువైద్యుడు / అమ్మినవారు చెప్పింది సరిచూసిన రోజు. కొన్న తేదీకి ముందు ఉండకూడదు. |  |
| `breeding.pregnancy.modeLabel` | How do you know when she was covered? \* | సంభోగం ఎప్పుడు అయిందో ఎలా తెలుసు? \* |  |
| `breeding.pregnancy.mode.serviceDate` | Service date | సంభోగం తేదీ |  |
| `breeding.pregnancy.mode.serviceDateHint` | The day she was covered, as seen or as the seller said | సంభోగం అయిన రోజు — మీరు చూసింది లేదా అమ్మినవారు చెప్పింది |  |
| `breeding.pregnancy.mode.monthsPregnant` | Months pregnant | ఎన్ని నెలల చూడి |  |
| `breeding.pregnancy.mode.monthsPregnantHint` | What the seller or the vet said, on the confirmation day | నిర్ధారించిన రోజున అమ్మినవారు లేదా పశువైద్యుడు చెప్పింది |  |
| `breeding.pregnancy.mode.expectedKidding` | Expected kidding date | అంచనా ప్రసవ తేదీ |  |
| `breeding.pregnancy.mode.expectedKiddingHint` | The kidding date the vet gave | పశువైద్యుడు చెప్పిన ప్రసవ తేదీ |  |
| `breeding.pregnancy.mode.foetalAge` | Age at the scan | స్కాన్‌లో వయసు |  |
| `breeding.pregnancy.mode.foetalAgeHint` | The age of the unborn kids the scan gave, in days | స్కాన్‌లో చెప్పిన కడుపులోని పిల్లల వయసు, రోజుల్లో |  |
| `breeding.pregnancy.serviceDateLabel` | Service date \* | సంభోగం తేదీ \* |  |
| `breeding.pregnancy.monthsLabel` | Months pregnant on the confirmation day \* | నిర్ధారించిన రోజున ఎన్ని నెలల చూడి \* |  |
| `breeding.pregnancy.expectedKiddingLabel` | Expected kidding date \* | అంచనా ప్రసవ తేదీ \* |  |
| `breeding.pregnancy.foetalAgeLabel` | Age of the unborn kids at the scan (days) \* | స్కాన్ రోజున కడుపులోని పిల్లల వయసు (రోజులు) \* |  |
| `breeding.pregnancy.preview.title` | What will be recorded | ఏమి నమోదు అవుతుంది |  |
| `breeding.pregnancy.preview.estimate` | Estimated service date: {date} | అంచనా సంభోగం తేదీ: {date} |  |
| `breeding.pregnancy.preview.expectedKidding` | Expected kidding: {date} | అంచనా ప్రసవం: {date} |  |
| `breeding.pregnancy.preview.gestationDay` | Day {day} of pregnancy today | ఈరోజు చూడి {day}వ రోజు |  |
| `breeding.pregnancy.preview.staysInQuarantine` | She stays in quarantine. When her batch is released she goes to the pregnancy pen for her day of pregnancy then. | ఇది క్వారంటైన్‌లోనే ఉంటుంది. దాని బ్యాచ్ విడుదల అయినప్పుడు, అప్పటి చూడి రోజుకు తగిన గర్భం దొడ్డికి వెళ్తుంది. |  |
| `breeding.pregnancy.preview.movesTo` | She moves to the {bucket} pen now. | ఇది ఇప్పుడే {bucket} దొడ్డికి మారుతుంది. |  |
| `breeding.pregnancy.preview.duties` | Her pre-kidding duties (ET+TT vaccine, birthing kit, kidding watch) are added; none is dated before today. | ప్రసవానికి ముందు పనులు (ET+TT టీకా, జనన కిట్, ప్రసవ గమనింపు) జోడించబడతాయి; ఏదీ ఈరోజు కంటే ముందు తేదీతో ఉండదు. |  |
| `breeding.pregnancy.kidCountLabel` | Kids detected | గుర్తించిన పిల్లలు |  |
| `breeding.pregnancy.kidCountUnknown` | Not known | తెలియదు |  |
| `breeding.pregnancy.sireLabel` | Which buck covered her? \* | ఏ మగ మేకతో సంభోగం అయింది? \* |  |
| `breeding.pregnancy.sireOffFarm` | An off-farm {noun} (the seller's or a neighbour's) | బయటి {noun} (అమ్మినవారిది లేదా పక్కవారిది) |  |
| `breeding.pregnancy.sireHerd` | Our herd {noun} (owner only) | మన మంద {noun} (యజమాని మాత్రమే) |  |
| `breeding.pregnancy.sireNoteLabel` | About the {noun} (optional) | {noun} గురించి (ఐచ్ఛికం) |  |
| `breeding.pregnancy.sireNotePlaceholder` | e.g. the seller's black buck | ఉదా: అమ్మినవారి నల్ల మగ మేక |  |
| `breeding.pregnancy.sireBreedLabel` | Breed of the {noun} (optional) | {noun} జాతి (ఐచ్ఛికం) |  |
| `breeding.pregnancy.buckLabel` | Herd {noun} \* | మంద {noun} \* |  |
| `breeding.pregnancy.buckTitle` | Choose the herd {noun} who covered her | సంభోగం చేసిన మంద {noun}ను ఎంచుకోండి |  |
| `breeding.pregnancy.buckHint` | Listed as of the estimated service date. Her kids are recorded as this {noun}'s. | అంచనా సంభోగం తేదీ నాటికి మందలో ఉన్నవి చూపిస్తాం. పిల్లలు ఈ {noun} పిల్లలుగా నమోదు అవుతాయి. |  |
| `breeding.pregnancy.ownerOnly` | Only the farm owner can record this. A manager can record a pregnancy only for a doe bought already pregnant (covered before her purchase date), with no herd buck named. | దీన్ని ఫారం యజమాని మాత్రమే నమోదు చేయగలరు. మేనేజర్ చూడితో కొన్న ఆడ మేకకు (కొన్న తేదీకి ముందే సంభోగం అయినది), మంద మగ మేక పేరు పెట్టకుండా మాత్రమే గర్భం నమోదు చేయగలరు. |  |
| `breeding.pregnancy.validation.selectDoe` | Select a {noun} | ఒక {noun}ను ఎంచుకోండి |  |
| `breeding.pregnancy.validation.dateRequired` | Pick a valid date | చెల్లుబాటు అయ్యే తేదీ ఎంచుకోండి |  |
| `breeding.pregnancy.validation.months` | Enter the months pregnant, for example 2 or 2.5 | ఎన్ని నెలల చూడో రాయండి, ఉదా 2 లేదా 2.5 |  |
| `breeding.pregnancy.validation.foetalAge` | Enter the age in whole days | వయసును పూర్తి రోజుల్లో రాయండి |  |
| `breeding.pregnancy.validation.afterConfirmation` | The service cannot be after the confirmation day | సంభోగం తేదీ నిర్ధారించిన రోజు తర్వాత ఉండకూడదు |  |
| `breeding.pregnancy.validation.tooSoonToConfirm` | A pregnancy can be confirmed only from about {days} days after the service. Check the dates. | సంభోగం అయిన దాదాపు {days} రోజుల తర్వాతే గర్భం నిర్ధారించగలం. తేదీలు సరిచూడండి. |  |
| `breeding.pregnancy.validation.tooLongAgo` | This puts the service more than {days} days ago, longer than any goat pregnancy. Check the estimate. | దీని ప్రకారం సంభోగం {days} రోజుల కంటే ముందే అయింది — ఏ మేక చూడి కూడా అంత కాలం ఉండదు. అంచనా సరిచూడండి. |  |
| `breeding.pregnancy.validation.confirmedBeforePurchase` | The confirmation cannot be before she was bought ({date}) | కొన్న తేదీ ({date}) కంటే ముందు నిర్ధారణ ఉండకూడదు |  |
| `breeding.pregnancy.validation.future` | Date can't be in the future | తేదీ భవిష్యత్తులో ఉండకూడదు |  |
| `breeding.pregnancy.validation.selectBuck` | Select the herd {noun} | మంద {noun}ను ఎంచుకోండి |  |
| `breeding.pregnancy.submit` | Record pregnancy | గర్భం నమోదు చేయండి |  |
| `breeding.pregnancy.retry` | Retry record pregnancy | గర్భం నమోదు మళ్లీ ప్రయత్నించండి |  |
| `breeding.pregnancy.toast` | Pregnancy recorded. | గర్భం నమోదు అయింది. |  |
| `breeding.pregnancy.estimatedBadge` | Estimated date | అంచనా తేదీ |  |
| `breeding.pregnancy.estimatedBadgeHint` | Service date estimated: a pregnancy recorded from an off-farm or unrecorded service | సంభోగం తేదీ అంచనా: బయటి మగ మేక లేదా నమోదు కాని సంభోగం వల్ల నమోదు చేసిన గర్భం |  |
| `kidding.dialog.outcomeNoteWithDam` | Alive {youngPlural} are auto-created as animals (source BORN, {parents}, raised alongside the dam in the RECOVERY bucket). A weaning task is auto-created for {parturition} date + {days} days. | బతికున్న {youngPlural} స్వయంచాలకంగా మేకలుగా సృష్టించబడతాయి (మూలం BORN, {parents}, కోలుకునే దశ దొడ్డిలో తల్లితో పాటు పెరుగుతాయి). {parturition} తేదీ + {days} రోజులకు పాలు మాన్పించే పని స్వయంచాలకంగా సృష్టించబడుతుంది. | Changed in breeding-01 round 3: 'తల్లి/తండ్రి లింక్' became {parents}, filled by kidding.dialog.parentsDamSire or kidding.dialog.parentsDamOnly; read the note with each. |
| `kidding.dialog.outcomeNotePens` | Alive {youngPlural} are auto-created as animals (source BORN, {parents}, raised in their sexed young-stock pens). A weaning task is auto-created for {parturition} date + {days} days. | బతికున్న {youngPlural} స్వయంచాలకంగా మేకలుగా సృష్టించబడతాయి (మూలం BORN, {parents}, మగ పిల్లల దొడ్డిలో, ఆడ పిల్లల దొడ్డిలో విడివిడిగా పెరుగుతాయి). {parturition} తేదీ + {days} రోజులకు పాలు మాన్పించే పని స్వయంచాలకంగా సృష్టించబడుతుంది. |  |
| `kidding.dialog.outcomeNoteQuarantine` | Alive {youngPlural} are auto-created as animals (source BORN, {parents}). The dam is in quarantine, so they stay with her in the QUARANTINE bucket until her batch's quarantine release moves them with her to the RECOVERY bucket. Do not move them out before that. A weaning task is auto-created for {parturition} date + {days} days. | బతికున్న {youngPlural} స్వయంచాలకంగా మేకలుగా సృష్టించబడతాయి (మూలం BORN, {parents}). తల్లి క్వారంటైన్‌లో ఉంది కాబట్టి, దాని బ్యాచ్ క్వారంటైన్ విడుదల అయ్యే వరకు అవి తల్లితో పాటు క్వారంటైన్ దొడ్డిలో ఉంటాయి; విడుదల రోజున తల్లితో కలిసి కోలుకునే దశ దొడ్డికి వెళ్తాయి. అంతకు ముందు వాటిని బయటకు తీయకండి. {parturition} తేదీ + {days} రోజులకు పాలు మాన్పించే పని స్వయంచాలకంగా సృష్టించబడుతుంది. | New in breeding-01 round 3 (the kidding note for a doe bought in kid); no native speaker has read it. Shown when the dam (bought in kid) is still in her purchase quarantine. The crew must read it as 'keep the kids with her in the quarantine pen until the batch's release; do not take them out before it': taking them to the recovery pen early breaks the quarantine. |
| `kidding.dialog.parentsDamSire` | dam/sire linked | తల్లి/తండ్రి లింక్ |  |
| `kidding.dialog.parentsDamOnly` | dam linked; no herd buck is recorded as sire | తల్లి లింక్ మాత్రమే; తండ్రిగా మన మందలోని మగ మేక నమోదు కాలేదు | New in breeding-01 round 3 (the kidding note for a doe bought in kid); no native speaker has read it. Fills {parents} in the three kidding notes when the service names no herd buck (an off-farm buck, or an AI straw): the kids get their dam, and no sire, on record. |
| `animals.create.sourcePurchased` | New purchase (arrives into quarantine) | కొత్తగా కొన్నది (క్వారంటైన్‌లోకి వస్తుంది) | Changed in animals-01; no native speaker has read it. The first entry mode (was 'కొనుగోలు చేయబడింది'): a goat bought now, which starts its 45-day quarantine. |
| `animals.create.sourceExistingPurchased` | Already on the farm – bought earlier | ఇప్పటికే ఫారంలో ఉంది – ముందే కొన్నది | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. The owner-only entry mode for a goat bought before the farm used the app: no quarantine. It sits beside 'చారిత్రక ఫారం-జన్మ దిగుమతి' (sourceBorn, unchanged), which the owner may want to read 'ఇప్పటికే ఫారంలో ఉంది – ఇక్కడే పుట్టింది' to match. |
| `animals.create.noGrantHint` | You cannot create animals directly: a new purchase needs purchases.manage, and adding goats already on the farm is owner-only. Ask the farm owner to record the purchase batch. | మీరు మేకలను నేరుగా చేర్చలేరు: కొత్త కొనుగోలుకు purchases.manage అవసరం, ఫారంలో ఇప్పటికే ఉన్న మేకలను యజమాని మాత్రమే చేర్చగలరు. కొనుగోలు బ్యాచ్‌ను నమోదు చేయమని ఫారం యజమానిని అడగండి. | Changed in animals-01; no native speaker has read it. |
| `animals.create.chooseBucket` | Choose a bucket | దొడ్డి ఎంచుకోండి | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.create.existingPurchasedNote` | For a goat the farm bought before it used this app: it goes straight into the bucket you choose, with no quarantine duties. Only the owner can add one, and the reason is kept on its record. | ఈ యాప్ వాడకముందే ఫారం కొన్న మేక కోసం: మీరు ఎంచుకున్న దొడ్డిలోకి నేరుగా వెళ్తుంది, క్వారంటైన్ పనులు ఉండవు. యజమాని మాత్రమే చేర్చగలరు, కారణం దాని రికార్డులో ఉంటుంది. | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.create.recentPurchaseHint` | Bought in the last 45 days? Use 'New purchase' with the real purchase date, so its quarantine is tracked. | గత 45 రోజుల్లో కొన్నారా? అసలు కొనుగోలు తేదీతో 'కొత్తగా కొన్నది' ఎంచుకోండి, అప్పుడు దాని క్వారంటైన్ లెక్కలో ఉంటుంది. | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.create.historicalExpenseHint` | A price books the purchase as an expense on the purchase date (leave it blank for no cost). | ధర రాస్తే కొనుగోలు తేదీన ఖర్చుగా నమోదవుతుంది (ఖర్చు వద్దంటే ఖాళీగా వదలండి). | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.create.saveAndAddAnother` | Save and add another | సేవ్ చేసి ఇంకొకటి చేర్చండి | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.validation.chooseBucket` | Choose the bucket this animal is in | ఈ మేక ఉన్న దొడ్డి ఎంచుకోండి | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.validation.existingNoQuarantine` | A goat already on the farm does not go into quarantine: choose the bucket it is in | ఫారంలో ఇప్పటికే ఉన్న మేక క్వారంటైన్‌లోకి వెళ్లదు: అది ఉన్న దొడ్డి ఎంచుకోండి | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `animals.validation.historicalPriceNeedsDate` | Enter the purchase date for this price: the expense is booked on that date | ఈ ధరకు కొనుగోలు తేదీ రాయండి: ఖర్చు ఆ తేదీన నమోదవుతుంది | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `dashboard.welcome.step1Description` | Add the goats you already own (no quarantine) — tags are how the whole farm connects. | మీ దగ్గర ఇప్పటికే ఉన్న మేకలను చేర్చండి (క్వారంటైన్ లేదు) — ట్యాగ్‌లే మొత్తం ఫారాన్ని కలుపుతాయి. | Changed in animals-01; no native speaker has read it. |
| `dashboard.welcome.step1Cta` | Add goats you own | ఉన్న మేకలను చేర్చండి | Changed in animals-01; no native speaker has read it. |
| `dashboard.welcome.step1NewPurchaseDescription` | Add each goat as it is bought: it starts its 45-day quarantine. The owner adds the goats already on the farm. | కొన్న ప్రతి మేకను కొన్నప్పుడే చేర్చండి: దానికి 45 రోజుల క్వారంటైన్ మొదలవుతుంది. ఫారంలో ఇప్పటికే ఉన్న మేకలను యజమాని చేరుస్తారు. | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `dashboard.welcome.step1NewPurchaseCta` | Add animal | మేక చేర్చు | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. |
| `purchases.releasePen` | After quarantine: {pen} | క్వారంటైన్ తర్వాత: {pen} | New in animals-01 (adding the goats already on the farm, and bought goats leaving quarantine by sex); no native speaker has read it. {pen} is the pen label (మగ పిల్లలు for a batch of males, ఫౌండేషన్ otherwise). |
| `purchases.form.createStubs` | Create animal stubs in QUARANTINE | క్వారంటైన్‌లో మేక స్టబ్‌లను సృష్టించండి | Changed in ui-bug-05: drops the bracketed 'ఆటో ట్యాగ్‌లు B…-001…', which promised the old generated tags. The ear-tags box above it now says how blank tags are numbered. |
| `purchases.earTags.label` | Ear tags (optional, one per line) | చెవి ట్యాగ్‌లు (ఐచ్ఛికం, ఒక్కో లైన్‌కు ఒకటి) | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. Writes లైన్‌కు, while the arrival-weights help beside it writes లైనుకు (purchases.form.weightsHelp_one): pick one spelling for both. |
| `purchases.earTags.countMismatch` | Enter exactly {count} ear tags, one per goat — {got} given | సరిగ్గా {count} చెవి ట్యాగ్‌లు ఇవ్వండి (ఒక్కో మేకకు ఒకటి) — {got} ఇచ్చారు | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. Shown when the number of tags is not the number of goats. |
| `purchases.earTags.pairing` | Write them in the same order as the weights: the first weight is the goat with the first tag. | బరువులు రాసిన వరుసలోనే ట్యాగ్‌లు రాయండి: మొదటి బరువు మొదటి ట్యాగ్ ఉన్న మేకది. | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. The crew must read it as 'write the tags in the same order as the weights: the first weight is the goat with the first tag'; a weight on the wrong goat skews its growth record. |
| `purchases.earTags.duplicate` | Ear tag {tag} is entered twice. Each goat needs its own tag. | చెవి ట్యాగ్ {tag} రెండుసార్లు రాశారు. ఒక్కో మేకకు వేరే ట్యాగ్ ఉండాలి. | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. |
| `purchases.earTags.taken` | Ear tag {tag} is already on a goat of this farm. Check the tag. | చెవి ట్యాగ్ {tag} ఈ ఫారంలో ఇప్పటికే ఒక మేకకు ఉంది. ట్యాగ్ సరిచూడండి. | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. |
| `purchases.earTags.lineTooLong` | Line {line}: an ear tag can have at most {max} characters | లైను {line}: చెవి ట్యాగ్‌లో గరిష్టంగా {max} అక్షరాలు మాత్రమే ఉండాలి | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. |
| `purchases.earTags.needStubs` | Ear tags need animal stubs to be written to | చెవి ట్యాగ్‌లు నమోదు చేయడానికి మేక స్టబ్‌లు కావాలి | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. Mirrors purchases.validation.weightsNeedStubs. |
| `purchases.autoTags.label` | Leave blank to number them B{batch}-01, B{batch}-02 ... | ఖాళీగా వదిలితే యాప్ B{batch}-01, B{batch}-02 ... అని సంఖ్యలు ఇస్తుంది | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. {batch} is filled with purchases.autoTags.batchNo (బ్యాచ్ నం. in angle brackets), since a batch's number is known only once it is created: read the two together. |
| `purchases.autoTags.batchNo` | \<batch no.> | \<బ్యాచ్ నం.> | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. |
| `serverErrors.tagReserved` | Tags like B12-01 are reserved for purchase batches. | B12-01 లాంటి ట్యాగ్‌లు కొనుగోలు బ్యాచ్‌లకు మాత్రమే. | New in ui-bug-05 (a purchase batch takes the goats' ear tags, or numbers them B12-01, B12-02 …); no native speaker has read it. Shown when a typed tag (Add animal, a kid's tag at kidding, a batch's ear tags) has the B12-01 shape the batches number their goats with. |
| `animals.filter.searchPlaceholder` | Search tag or name… | ట్యాగ్ లేదా పేరు వెతకండి… | Changed in ui-bug-06 from 'ట్యాగ్‌తో వెతకండి…' (search by tag): the box also finds a goat by name. The words are the animal picker's (picker.animal.searchPlaceholder); read both. |
| `animals.list.sortNeedsOnePage` | Sorting works when the list fits on one page — filter by pen or male/female first. | జాబితా ఒకే పేజీలో సరిపోతేనే క్రమంలో అమర్చడం పనిచేస్తుంది — ముందుగా దొడ్డి లేదా మగ/ఆడ ద్వారా ఫిల్టర్ చేయండి. | New in ui-bug-06 (the Animals list shows the goats on the farm by default and sorts only a list that fits on one page); no native speaker has read it. Shown above the table when the list runs past one page and the Tag, Age and Weight headers stop sorting. 'క్రమంలో అమర్చడం' (arranging in order) stands for sorting, and 'ఫిల్టర్ చేయండి' keeps the English 'filter' the page's selects already use (animals.filter.byBucket); మగ/ఆడ are the sex filter's own labels. The crew must read it as 'pick a pen or male/female first, then sort'. |
| `tasks.recurConfirm.body` | This duty repeats every {days} days. Completing it now schedules the next occurrence for {date}. | ఈ పని ప్రతి {days} రోజులకు ఒకసారి వస్తుంది. ఇప్పుడు పూర్తి చేస్తే తర్వాతి పని {date} నాడు షెడ్యూల్ అవుతుంది. | Unchanged, and now true for cleaning too: completing a recurring duty schedules the next one on {date}. Shown above tasks.recurConfirm.verifyNote for a cleaning duty; read the two together. |
| `tasks.recurConfirm.reworkBody` | This duty was sent back for rework. Completing it again keeps the existing schedule. | ఈ పనిని మళ్లీ చేయమని తిరిగి పంపారు. మళ్లీ పూర్తి చేసినా తర్వాతి పనుల తేదీలు మారవు. | New in duties-01 (a recurring cleaning keeps its daily schedule while it waits for the supervisor's check); no native speaker has read it. Shown instead of tasks.recurConfirm.body when the supervisor sent the duty back. The crew must read it as 'do it again; the next days' duties stay as they are', not that the schedule was cancelled. |
| `tasks.recurConfirm.verifyNote` | A supervisor still checks this cleaning. The check does not change the next date. | ఈ శుభ్రం చేసే పనిని సూపర్‌వైజర్ తర్వాత తనిఖీ చేస్తారు; ఆ తనిఖీ వల్ల తర్వాతి పని తేదీ మారదు. | New in duties-01 (a recurring cleaning keeps its daily schedule while it waits for the supervisor's check); no native speaker has read it. 'సూపర్‌వైజర్' is the loanword for whoever verifies (the Cleaner Manager or the owner); if the crew says మేనేజర్ for that person, use it. The crew must read it as 'the check comes later and does not move the next cleaning'. |
