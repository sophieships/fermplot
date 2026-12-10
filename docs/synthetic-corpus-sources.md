# Synthetic corpus — literature sources

This document gives parameter ranges and trajectory signatures for the six process
families in the alpha designed corpus. Each row has a citation. The literature lane
(L1) owns this document. Simulator authors add a citation line next to each parameter
they take from it.

**How to read a row.** A number in a row is the value its cited source reports. A row
that cites a source for a mechanism, a definition, or a model structure takes no number
from it. Rows marked **EJ** give *engineering judgment*, or plausible values that no
source in this file supports. Treat EJ values as adjustable assumptions.

A row identifies the scope if the source measured one strain, one clone, or one scale.
A single measurement has only that scope.

Abbreviations

- DCW means dry cell weight.
- WCW means wet cell weight.
- VCD means viable cell density.
- OUR means oxygen uptake rate.
- CER means carbon dioxide evolution rate.
- RQ means respiratory quotient.
- qP means specific productivity.
- IVCD/IVCC means integral of viable cell density.
- DO means dissolved oxygen.
- DPI means days post-induction.
- TS means temperature shift.

## Gas exports

Every generated process CSV records `Air Flow (NL/min 0°C 1 atm)`. This is the total dry
inlet flow at the meter's reference conditions. The CSV also records `Inlet O2 (%)`, the
oxygen mole fraction as a percent. The catalog maps them to `airflow_lpm` (canonical
`mol/h`) and `inlet_o2_percent` (`%`). The inlet reading includes oxygen enrichment.
The outlet analyzer records `O2 (%)` and `CO2 (%)` on the same dry basis.

The manifest supplies the fixed inlet CO₂ mole fraction of 0.0004. On load, fermPlot
declares one dry inlet and one dry outlet using the ingested channels. The gas balance
supplies outlet flow, OUR, CER, RQ and the gas terms for closure. The exported
`OUR (mmol/L*hr)` and `CER (mmol/L*hr)` appear beside these results as **Reported**.
The CHO file supplies titer and IVCD, the inputs to cell-specific productivity.
[Reactor gas contract](contracts/reactor-gas.md#outlet-flow-and-exchange-rates)

## Elemental composition

`backend/scripts/synth_data/organisms/chemistry.py` holds the molar mass, the carbon and nitrogen atoms and the
degree of reduction of each simulated compound.

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Molar mass and atom counts of the pure compounds | from the molecular formula and standard atomic weights | standard values, not cited | — |
| Degree of reduction, reference state | electrons per C-mol relative to CO2, H2O and NH3; the penicillin and penicilloic acid values also count sulfur at +6 | Roels 1983, *Energetics and Kinetics in Biotechnology*, Elsevier Biomedical Press, Amsterdam, ISBN 0-444-80442-0 | — |
| Lumped feed amino acids and protein | CH1.9O0.5N0.25 and CH1.58O0.31N0.27 per C-mol | **EJ** — no source recorded | — |

---
## 1. *E. coli* fed-batch, recombinant protein (BL21(DE3) / K-12, glucose, IPTG)

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| mu_max, 37 C, glucose batch: BL21 (B) / HMS174 (K-12) / RV308 (K-12) | 0.73 ± 0.01 / 0.42 ± 0.03 / 0.70 ± 0.03 1/h | Marisch et al. 2013, PLOS ONE 8(8):e70516 | [10.1371/journal.pone.0070516](https://doi.org/10.1371/journal.pone.0070516) |
| mu_max, W3110 and ptsG-knockout derivatives, 37 C, defined medium | 0.36–0.62 1/h | Krausch et al. 2023, Bioengineering 10(7):808 | [10.3390/bioengineering10070808](https://doi.org/10.3390/bioengineering10070808) |
| mu_max at 30 C / 25 C | ~0.30–0.45 / ~0.20–0.30 1/h | **EJ** — no source in this file measured a 25/30/37 C series on one strain | — |
| Yxs, aerobic defined medium | 0.39–0.56 g/g (0.45–0.53 typical) | Krausch et al. 2023, Bioengineering | [10.3390/bioengineering10070808](https://doi.org/10.3390/bioengineering10070808) |
| Yxs, batch on 40 g/L glucose: BL21 / HMS174 / RV308 | 0.45 ± 0.00 / 0.34 ± 0.01 / 0.40 ± 0.04 g/g | Marisch et al. 2013, PLOS ONE | [10.1371/journal.pone.0070516](https://doi.org/10.1371/journal.pone.0070516) |
| Maintenance coefficient qm, 37 C | 0.044–0.056 g glucose/g DCW/h | Krausch et al. 2023, Bioengineering | [10.3390/bioengineering10070808](https://doi.org/10.3390/bioengineering10070808) |
| **Acetate** — mechanism | excreted once specific glucose uptake exceeds maximum respiratory capacity | Xu, Jahic & Enfors 1999, Biotechnol Prog 15(1):81–90 (abstract) | [10.1021/bp9801087](https://doi.org/10.1021/bp9801087) |
| Critical mu for acetate onset, 37 C | ~0.20–0.30 1/h (K-12), ~0.35 1/h (B strains) | **EJ for the figures**; direction supported by Marisch 2013 and Son 2011 below | — |
| Acetate in a 40 g/L glucose batch: BL21 / HMS174 / RV308 | 1.30 ± 0.10 / 5.93 ± 0.21 / 5.53 ± 0.42 g/L | Marisch et al. 2013, PLOS ONE | [10.1371/journal.pone.0070516](https://doi.org/10.1371/journal.pone.0070516) |
| Acetate at high density, JM109 (K-12) vs BL21 (B) | 9.0 vs ~3.0 g/L; final OD600 30 vs 44 | Son et al. 2011, Microb Cell Fact 10:52 | [10.1186/1475-2859-10-52](https://doi.org/10.1186/1475-2859-10-52) |
| Acetate switch (production → co-consumption) | ~10 mM (≈ 0.6 g/L) external acetate | Millard et al. 2021, eLife 10:e63661 | [10.7554/eLife.63661](https://doi.org/10.7554/eLife.63661) |
| Acetate inhibition of growth | mu falls monotonically over 10–100 mM (0.6–6 g/L) acetate | Millard et al. 2021, eLife | [10.7554/eLife.63661](https://doi.org/10.7554/eLife.63661) |
| **Feed** — mu_set, non-induced exponential feed | 0.12–0.22 1/h; ~0.1 1/h after induction | Gupta & Edula 2021, IntechOpen book chapter | [10.5772/intechopen.99288](https://doi.org/10.5772/intechopen.99288) |
| DCW at induction (2 L bench) | 35–40 g/L | Kopp et al. 2020, Front Bioeng Biotechnol | [10.3389/fbioe.2020.573607](https://doi.org/10.3389/fbioe.2020.573607) |
| DCW at harvest, defined / complex medium | 20.4–34.5 / 31.8–39.2 g/L | Cardoso et al. 2020, Biotechnol Rep 26:e00441 | [10.1016/j.btre.2020.e00441](https://doi.org/10.1016/j.btre.2020.e00441) |
| Residual glucose under a glucose-limited feed | 0.05–1 g/L | **EJ** | — |
| **Titer** — soluble, defined medium, 27 / 32 / 37 C, 1.0 mM IPTG | 3.1 ± 0.5 / 3.8 ± 0.4 / 3.4 ± 0.3 g/L | Cardoso et al. 2020, Biotechnol Rep (Table 1) | [10.1016/j.btre.2020.e00441](https://doi.org/10.1016/j.btre.2020.e00441) |
| Titer, cytoplasmic vs periplasmic, same host and feed | 17.64 ± 0.67 vs 4.87 ± 0.09 g/L after 12 h induction | Kopp et al. 2020, Front Bioeng Biotechnol | [10.3389/fbioe.2020.573607](https://doi.org/10.3389/fbioe.2020.573607) |
| Inclusion-body titer, fed-batch vs batch (PDGF) | 3.14 ± 0.11 vs 0.12 ± 0.02 g/L (26-fold) | Ganjave et al. 2021, Biotechnol Rep 33:e00694 | [10.1016/j.btre.2021.e00694](https://doi.org/10.1016/j.btre.2021.e00694) |
| **IPTG saturation** — best concentration across 28–37 C | 0.05–0.1 mM, "10–20 times lower than conventional guidelines suggest" (28 C → 0.1; 34–37 C → 0.05) | Mühlmann et al. 2017, Microb Cell Fact 16:220 | [10.1186/s12934-017-0832-4](https://doi.org/10.1186/s12934-017-0832-4) |
| High-IPTG burden | ≥ 0.2 mM: severe metabolic stress, drastically reduced oxygen transfer rate, minimal biomass accumulation | Mühlmann et al. 2017, Microb Cell Fact | [10.1186/s12934-017-0832-4](https://doi.org/10.1186/s12934-017-0832-4) |
| IPTG effect size on titer and biomass (flask, induction at OD 2.0) | 0.1 mM → 288 mg/L and 1.6 g/L DCW; 1.0 mM → 221 mg/L and 1.3 g/L (−23 % titer, −19 % biomass) | Larentis et al. 2014, BMC Res Notes 7:671 | [10.1186/1756-0500-7-671](https://doi.org/10.1186/1756-0500-7-671) |
| Low-temperature induction and soluble yield | 4 C/72 h at OD 0.1 → 3.6 mg soluble (30 % yield) vs 1.4 mg (8 %) at OD 0.6; 15 C/18 h comparable at 3.5–3.8 mg | San-Miguel, Pérez-Bermúdez & Gavidia 2013, SpringerPlus 2:89 | [10.1186/2193-1801-2-89](https://doi.org/10.1186/2193-1801-2-89) |
| **Gas and control** — DO setpoint | 30 % air sat. during growth; 60–80 % at the batch/fed-batch transition | Marisch et al. 2013, PLOS ONE; Gupta & Edula 2021 | [10.1371/journal.pone.0070516](https://doi.org/10.1371/journal.pone.0070516) |
| DO cascade order | agitation to max, then air sparge to max, then progressive replacement of air by pure O2 | Moreno-Cid et al., Bionet bBreath white paper (undated) | [bionet.com PDF](https://bionet.com/wp-content/uploads/2021/10/WHITE-PAPER_Microbial-respiration.pdf) |
| RQ, balanced aerobic growth on glucose | should not exceed 1.0 | Moreno-Cid et al., Bionet | [bionet.com PDF](https://bionet.com/wp-content/uploads/2021/10/WHITE-PAPER_Microbial-respiration.pdf) |
| RQ during overflow | > 1.1 | **EJ** | — |
| OUR at high cell density; masked hypoxia | up to ~350 mmol O2/L/h; off-gas O2 below 10 % while DO still reads 30 % under cascade control | Moreno-Cid et al., Bionet | [bionet.com PDF](https://bionet.com/wp-content/uploads/2021/10/WHITE-PAPER_Microbial-respiration.pdf) |
| kLa, 2 L bench / 250–2,000 L with O2 enrichment | 100–400 / 150–500 1/h | **EJ** — the range is not taken from a source; García-Ochoa & Gómez 2009 (Biotechnol Adv 27:153–176, [10.1016/j.biotechadv.2008.10.006](https://doi.org/10.1016/j.biotechadv.2008.10.006)) tabulates kLa by scale. Large-scale OTR being lower than bench is stated by Moreno-Cid et al. | — |

**Trajectory signature.** Growth starts with a lag of half an hour to two hours. The
culture then grows exponentially on batch glucose. The log(DCW) trace is straight, with
a doubling time near one hour at 37 C. DO falls steeply, and the agitation cascade steps
up in response.

Glucose runs out slowly at first, then drops almost vertically within two or three
samples. DO spikes back toward saturation. Off-gas CO2 falls sharply, and the culture
starts consuming batch acetate again. That spike is the cue to start the feed.

In the feed phase, residual glucose stays near the detection limit. Biomass rises along
a shallower log-linear slope that reflects the feed (mu 0.1–0.2 1/h) instead of mu_max.
The pump trace shows an exponential or stepped pattern. Base accumulates in steps.
OUR and CER track the feed, and RQ stays near 1.0.

At induction, temperature ramps to 25–30 C, DO dips, and OUR rises. Growth then flattens
while product accumulates. Rising acetate during feeding shows that the feed exceeds
respiratory capacity. The same plot shows RQ above 1.1 and slower growth without
substrate limitation. At high IPTG, growth stops almost at induction, OUR falls, and
titer is lower than at a tenth of the inducer.

---

## 2. CHO fed-batch mAb (14-day)

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Peak VCD, standard fed-batch | 17–22 ×10⁶ cells/mL; ~20 ×10⁶ at ~day 5 in a 12-d run | Yongky et al. 2019, mAbs; Schulze et al. 2022, Biotechnol Prog | [10.1080/19420862.2019.1652075](https://doi.org/10.1080/19420862.2019.1652075), [10.1002/btpr.3213](https://doi.org/10.1002/btpr.3213) |
| Viability at harvest | 57–82 % at day 17 (harvest VCD 12–17 ×10⁶); ~85 % at day 12; platform spec "> 50 % at harvest" | Ruhl 2013, BMC Proc; Schulze 2022, Biotechnol Prog; Tindal 2016 | [10.1186/1753-6561-7-S6-P32](https://doi.org/10.1186/1753-6561-7-S6-P32), [10.1002/btpr.3213](https://doi.org/10.1002/btpr.3213) |
| Harvest criterion in practice | terminate when viability < 70 % | Lemire 2025, Biotechnol Prog | [10.1002/btpr.70073](https://doi.org/10.1002/btpr.70073) |
| mu, exponential phase (2 L and 2,000 L) | 0.58 ± 0.09 1/day → doubling ≈ 29 h | Ben Yahia et al. 2017, Biotechnol Bioeng 114(4):785 | [10.1002/bit.26214](https://doi.org/10.1002/bit.26214) |
| mu, early exponential | 0.52–0.63 rising to 0.72 1/day (doubling 23–32 h) | Walther et al. 2025, Front Bioeng Biotechnol | [10.3389/fbioe.2025.1608889](https://doi.org/10.3389/fbioe.2025.1608889) |
| qP, conventional fed-batch | ~24 pg/cell/day; 26–37 intensified; 14.6–19 on a platform mAb; 60.5 on a high-performing host | Schulze 2022; Janoschek 2019, Biotechnol Prog; Lemire 2025; Saeki 2024 | [10.1002/btpr.3213](https://doi.org/10.1002/btpr.3213), [10.1002/btpr.2757](https://doi.org/10.1002/btpr.2757) |
| Final titer, typical / modern / high | 2–6 g/L; 3.37–3.62 g/L at 12 d; > 8–10 g/L industrial | Kochanowski 2011, BMC Proc 5(S8):P75; Schulze 2022; Ruhl 2013; Xiao 2021, Life 11:945 | [10.1186/1753-6561-5-S8-P75](https://doi.org/10.1186/1753-6561-5-S8-P75), [10.3390/life11090945](https://doi.org/10.3390/life11090945) |
| Daily feed volume | 3.1–5 % of initial volume/day; 4 % + 4 % v/v per bolus; 8–12 % in a high-feed intensified process | Yongky 2019, mAbs; Schulze 2022; Saeki 2024 | [10.1080/19420862.2019.1652075](https://doi.org/10.1080/19420862.2019.1652075), [10.1007/s10616-024-00669-4](https://doi.org/10.1007/s10616-024-00669-4) |
| Glucose operating band, bolus feeding | maintained 1–6 g/L, floor ≥ 3 g/L, 5 g/L setpoint; continuous feed holds 6 ± 0.25 g/L | Kochanowski 2011; Tindal 2016, Sartorius; Schulze 2022 | [10.1186/1753-6561-5-S8-P75](https://doi.org/10.1186/1753-6561-5-S8-P75) |
| Lactate peak | ~20 mM (1.8 g/L) at 2 DPI; 20 mM standard vs < 10 mM intensified; 3.1 g/L high-feed | Lemire 2025; Schulze 2022; Saeki 2024 | [10.1002/btpr.70073](https://doi.org/10.1002/btpr.70073) |
| **Lactate shift — timing** | control cultures "started to consume lactate around day 5"; clone-dependent, after 2 DPI vs after 4 DPI; follows the temperature shift | Brunner et al. 2017, Eng Life Sci; Lemire 2025 | [10.1002/elsc.201700131](https://doi.org/10.1002/elsc.201700131), [10.1002/btpr.70073](https://doi.org/10.1002/btpr.70073) |
| Lactate shift — trigger and blockers | begins when the redox variable R falls below 1; elevated pCO2 (150 mmHg) abolishes the shift and cuts titer 2.2 → 1.4 g/L; low DO promotes accumulation | Brunner et al. 2017, Eng Life Sci; Yin et al. 2025, Cytotechnology | [10.1002/elsc.201700131](https://doi.org/10.1002/elsc.201700131) |
| Ammonium: measured peak / inhibition | 3.8 mM peak in a well-fed process; > 5.1 mM inhibits growth; 0–10 mM spike tolerated by some lines; 30 mM sharply reduces VCD | Saeki 2024; Xing 2008; Lao & Toth 1997; Xu WJ 2023 review, Appl Microbiol Biotechnol | [10.1021/bp070466m](https://doi.org/10.1021/bp070466m), [10.1007/s00253-022-12342-x](https://doi.org/10.1007/s00253-022-12342-x) |
| Osmolality: start → end | 320 mOsm/kg start; 343–348 (low feed) or 379–419 (high feed) at harvest; ~360 typical; process range 300–450 | Alhuthali 2021, Int J Mol Sci 22:3290; Lemire 2025; Janoschek 2019; Xu WJ 2023 | [10.3390/ijms22073290](https://doi.org/10.3390/ijms22073290), [10.1002/btpr.2757](https://doi.org/10.1002/btpr.2757) |
| **Temperature shift — setpoints and timing used** | 36.5 → 33 C at 60 h or on day 6; 37 → 32 C after 2 DPI; 36.5 → 33–34 C on days 4–6 | Brunner 2017; Yin 2025; Lemire 2025; Yongky 2019 | [10.1002/elsc.201700131](https://doi.org/10.1002/elsc.201700131) |
| **TS effect (1)** | 37 → 33 C: max VCD significantly reduced, titer +48 % (high producer) and +28 % (low producer), higher viability, p < 0.001 | Zhu et al. 2023, Biotechnol Prog | [10.1002/btpr.3352](https://doi.org/10.1002/btpr.3352) |
| **TS effect (2)** | 37 → 31 C at day 4 (pH 6.8): viability at day 11 70 % vs 29 % control; titer 460 vs 200 mg/L (2.3×); qP +35 % | Oguchi et al. 2007, Cytotechnology | [10.1007/s10616-007-9059-2](https://doi.org/10.1007/s10616-007-9059-2) |
| **TS effect (3), kinetics vs temperature** | over 32–36.5 C: mu_max falls to ~39 % of its 36.5 C value at 32 C; death rate 0.49 → 0.05 1/day; productivity constant +30 %; "even a 1–1.5 C difference affected performance" | Xu J et al. 2019, mAbs 11(1) | [10.1080/19420862.2018.1525262](https://doi.org/10.1080/19420862.2018.1525262) |
| pH setpoint | 6.9 ± 0.3, 7.0 ± 0.2 (2 L and 2,000 L), 7.1, 7.15; below 6.8 or above 7.6 inhibits growth | Yin 2025; Ben Yahia 2017; Schulze 2022; Xu WJ 2023 review | [10.1002/bit.26214](https://doi.org/10.1002/bit.26214), [10.1007/s00253-022-12342-x](https://doi.org/10.1007/s00253-022-12342-x) |
| DO setpoint | 40 % most common (2 L and 2,000 L); 20/40/60 % screened with DO the largest effect on titer; 60 % also used; 30–50 % is the conventional band | Ben Yahia 2017; Brunner 2017; Yin 2025; band itself **EJ** | [10.1002/bit.26214](https://doi.org/10.1002/bit.26214) |
| qO2 | 5.14–5.77 pmol/cell/day (2.14–2.40 ×10⁻¹⁰ mmol/cell/h) at DO 50 %, pH 6.8, 36.5 C; qCO2 5.31–6.36; RQ 0.98–1.14 | Goudar et al. 2011, Biotechnol Prog 27(5) | [10.1002/btpr.646](https://doi.org/10.1002/btpr.646) |
| IVCD / IVCC | trapezoidal integral of VCD over time; qP = slope of titer vs IVCD. Worked point: 180.71 ×10⁹ cell·day/L with 3.62 g/L and qP 24.16 pg/cell/day | Janoschek et al. 2019, Biotechnol Prog | [10.1002/btpr.2757](https://doi.org/10.1002/btpr.2757) |

**Trajectory signature.** From a 0.3–0.5e6 seed, VCD rises log-linearly for four or five
days at 0.55–0.72 1/day. It reaches a broad, rounded peak of 15–25e6 between day 5 and
day 9. Feeding and the temperature shift flatten growth before anything runs out.

Viability stays above 95 % through the VCD peak. It stays level for two to four days,
then falls roughly linearly to 55–80 % by day 14. The change in slope visibly follows
the VCD maximum. Titer stays flat for three days. From day 4 it rises nearly linearly
at slope qP × VCD and keeps rising after VCD starts to fall. Half the product comes from
that period after the temperature shift.

Lactate rises quickly to 1.5–3 g/L around day 2–4 and levels off briefly. It then
declines clearly as net consumption starts around day 4–5. Lactate that still rises at
day 14 signals a sick or CO2-stressed run.

Bolus feeding gives glucose a sawtooth pattern. Each feed causes a vertical jump,
followed by a concave 24-hour decay that steepens as cell mass grows. The jumps grow
taller, and the troughs tighten around the 3 g/L floor. Continuous feeding gives a
nearly flat trace, which distinguishes that feed mode. Ammonium rises to 2–5 mM.
Osmolality increases in steps with each feed.

The same plot must show the changes that accompany the temperature step to 31–33 C on day 3–6.
Growth stops within a day. The decline in viability slows. Lactate consumption starts at or
just after the step. The titer slope steepens.

---

## 3. *Komagataella phaffii* / *Pichia pastoris* (glycerol batch → glycerol fed-batch → methanol induction)

"Invitrogen 2002" = *Pichia Fermentation Process Guidelines*, version B 053002, Invitrogen Corp.,
[PDF at assets.thermofisher.com](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf).
Page numbers are that PDF's.

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Glycerol at batch start | 40.0 g/L (4 % w/v); "maximum level of 4 % … due to toxicity problems with higher levels" | Invitrogen 2002, p.5 + recipes p.11 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| pH | 5.0–6.0 (3.0 as a protease-suppression option); batch set to 5.0 with 28 % NH4OH | Invitrogen 2002, pp.1, 4, 5 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| DO setpoint; agitation and aeration | > 20 % air sat.; 500–1500 rpm, 0.1–1.0 vvm air, O2 supplement 0.1–0.3 vvm | Invitrogen 2002, pp.1–3 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| mu_max on glycerol | 0.24 ± 0.01 1/h (Mut+, flask); 0.18 1/h (wild type) → doubling 2.9–3.9 h (derived) | Singh & Narang 2023, Front Bioeng Biotechnol 11:1123703; Cos et al. 2006, Microb Cell Fact 5:17 | [10.3389/fbioe.2023.1123703](https://doi.org/10.3389/fbioe.2023.1123703), [10.1186/1475-2859-5-17](https://doi.org/10.1186/1475-2859-5-17) |
| Yxs on glycerol | 0.61 ± 0.03 g/g (flask); 0.62–0.71 (mean 0.67 ± 0.04) in chemostat over mu 0.035–0.154 1/h; maintenance 0.07 g/g/h | Singh & Narang 2023; Tomàs-Gamisans et al. 2018, Microb Biotechnol 11:224–237 | [10.1111/1751-7915.12871](https://doi.org/10.1111/1751-7915.12871) |
| Glycerol batch duration; DCW at its end | 18–24 h, ended by the DO rise to 100 %; ~20 g DCW/L, 90–150 g/L wet cells | Invitrogen 2002, p.4; Cos et al. 2006, Microb Cell Fact | [10.1186/1475-2859-5-17](https://doi.org/10.1186/1475-2859-5-17) |
| Glycerol fed-batch | 18.15 mL/h per L initial volume of 50 % w/v glycerol + PTM1, ~4 h; ends at 180–220 g/L wet cells | Invitrogen 2002, p.5 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| mu_max on methanol, Mut+ | 0.028–0.154 1/h across recombinant strains; single-protein fits 0.046 (hirudin), 0.059 (RoL), 0.071–0.08 (BoNT/A Hc), 0.084 (chymotrypsinogen B), 0.16 (HSA) | Barone et al. 2023, Biomolecules 13:441; Zhang et al. 2000, Biotechnol Bioeng 70:1–8; Cos et al. 2006 Table 3 | [10.3390/biom13030441](https://doi.org/10.3390/biom13030441), [10.1186/1475-2859-5-17](https://doi.org/10.1186/1475-2859-5-17) |
| mu_max on methanol, Mut^S | 0.011–0.035 1/h | Barone et al. 2023, Biomolecules | [10.3390/biom13030441](https://doi.org/10.3390/biom13030441) |
| Yxs on methanol | 0.38–0.42 (mean 0.40 ± 0.01) g/g chemostat; independently Ys/x 2.16 ± 0.08 g MeOH/g X → 0.46 g/g, ms 0.014 g/g/h | Tomàs-Gamisans et al. 2018; Garrigós-Martínez et al. 2019, Microb Cell Fact 18:187 | [10.1111/1751-7915.12871](https://doi.org/10.1111/1751-7915.12871), [10.1186/s12934-019-1240-8](https://doi.org/10.1186/s12934-019-1240-8) |
| **Methanol toxicity threshold S_crit** | 3.65 g/L — "growth can be defined as either methanol-limited or methanol-inhibited and is delineated at a methanol concentration of 3.65 g/L"; above it Yx/MeOH falls and maintenance rises. Across proteins: 3.09, 3.5, 3.65, 4.0, 5.5 g/L | Zhang et al. 2000, Biotechnol Bioeng 70:1–8; Cos et al. 2006 Table 3 | [10.1002/1097-0290(20001005)70:1](https://doi.org/10.1002/1097-0290(20001005)70:1%3C1::AID-BIT1%3E3.0.CO;2-Y) |
| Methanol setpoints used in practice | 0.3 g/L (temperature-limited fed-batch); ~2 g/L (Mut^S CSTR, "below the inhibitory level"); 5 g/L (Mut^S angiostatin) | Jahic et al. 2003, Microb Cell Fact 2:6; d'Anjou & Daugulis 2001, Biotechnol Bioeng 72:1–11 | [10.1186/1475-2859-2-6](https://doi.org/10.1186/1475-2859-2-6) |
| **Methanol adaptation** | start at 3.6 mL/h/L; "during the first 2–3 hours methanol will accumulate and the dissolved oxygen values will be erratic while the culture adapts"; fully adapted at 2–4 h; hold ≥ 1 h before doubling the rate | Invitrogen 2002, p.6 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| Methanol feed ramp | Mut+: 3.6 → 7.3 → (after 2 h) 10.9 mL/h/L held to end. Mut^S: 1 mL/h/L for 2 h, +10 % every 30 min to 3 mL/h/L | Invitrogen 2002, pp.6–7 | [PDF](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/pichiaferm_prot.pdf) |
| Induction and total duration | ~70 h induction (Mut+), ~100 h (Mut^S); total ≈ 92–98 h; 175 h for extended TLFB runs | Invitrogen 2002, pp.6–7; Jahic et al. 2003, Microb Cell Fact | [10.1186/1475-2859-2-6](https://doi.org/10.1186/1475-2859-2-6) |
| Cell density at harvest | 350–450 g/L wet cells; > 100 g DCW/L industrially (100–120 typical); 165 g/L in a 175 h TLFB | Invitrogen 2002, p.6; Liu et al. 2016, Sci Rep 6:18439; Jahic et al. 2003 | [10.1038/srep18439](https://doi.org/10.1038/srep18439) |
| qO2 on methanol / on glycerol | 2.98–8.22 / 0.82–2.92 mmol O2/g DCW/h over mu 0.035–0.154 1/h; independently 120–170 mg O2/g/h (3.8–5.3 mmol/g/h) on methanol | Tomàs-Gamisans et al. 2018 Table 1; Cozmar et al. 2026, Microb Cell Fact 25:96 | [10.1111/1751-7915.12871](https://doi.org/10.1111/1751-7915.12871), [10.1186/s12934-026-02968-1](https://doi.org/10.1186/s12934-026-02968-1) |
| **RQ on methanol / on glycerol** | 0.51–0.53 (mean 0.52 ± 0.01) / 0.60–0.67 (mean 0.63 ± 0.03), measured in chemostat | Tomàs-Gamisans et al. 2018, Microb Biotechnol Table 1 | [10.1111/1751-7915.12871](https://doi.org/10.1111/1751-7915.12871) |
| **Lower induction temperature — effect** | 30 C methanol fed-batch: 1 g/L, heavily proteolysed. Temperature-limited fed-batch (down to 12 C): 2 g/L full-length, no proteolysis; dead cells 4 % vs 12 %; specific AOX activity 3.5× | Jahic et al. 2003, Microb Cell Fact 2:6 | [10.1186/1475-2859-2-6](https://doi.org/10.1186/1475-2859-2-6) |
| pH and product integrity | yield rose over pH 3–7 but product at pH 7 was partly degraded; optimum pH 6 (255 mg/L intact). Lowering to pH 3.0 inhibits neutral proteases | Schipperus et al. 2009, Appl Microbiol Biotechnol 85:293–301; Invitrogen 2002, p.5 | [10.1007/s00253-009-2082-9](https://doi.org/10.1007/s00253-009-2082-9) |

**Trajectory signature.** During the glycerol batch, the culture grows near mu_max and
doubles in three hours. DO falls steadily from near 100 % to just above the 20 % floor.
Glycerol depletion at 18–24 h is the defining event. Respiration falls sharply within
minutes.

DO returns toward 100 % in a near-vertical spike, the clearest sign on the plot.
Biomass stays near 20 g DCW/L at that point.

The glycerol feed drives DO straight back down and holds it flat for four hours.
Biomass rises linearly at a rate set by the feed. AOX1 repression keeps product at
exactly zero.

The switch to methanol starts a two- to three-hour period of erratic, noisy DO. Methanol
accumulates temporarily. When adaptation ends, the DO trace settles and recovery from a
spike takes less than a minute. Use that settling as the sign of completed adaptation
independent of elapsed time.

Each feed step lowers DO and raises OUR. RQ drops from ~0.63 on glycerol to ~0.52 on
methanol and stays there. If RQ rises toward 1, methanol is accumulating past ~3.6 g/L
into the range that inhibits growth. Biomass keeps rising, but more slowly as Yxs falls
from 0.67 to 0.40 g/g.

Product remains undetectable for fifty hours. It appears a few hours after adaptation
and then accumulates almost linearly. Constant qP on nearly constant biomass makes titer
track integrated methanol much more closely than biomass. Falling titer with flat biomass
indicates proteolysis from dying cells. A DO drop without recovery after a feed step shows
that transfer reached its limit. Reduce feed before reducing agitation.

---

## 4. *Saccharomyces cerevisiae*, aerobic high-glucose ethanol (Crabtree)

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| mu_max, aerobic batch on glucose, defined medium | 0.42 1/h (industrial DS28911); 0.38 ± 0.02 (CEN.PK113-7D); 0.35 (2 % glucose) | van Hoek, van Dijken & Pronk 1998, Appl Environ Microbiol 64:4226; Perli et al. 2020, AEM 86:e00388-20; Otterstedt et al. 2004, EMBO Rep 5:532 | [PMC106631](https://pmc.ncbi.nlm.nih.gov/articles/PMC106631/), [10.1128/AEM.00388-20](https://doi.org/10.1128/AEM.00388-20), [10.1038/sj.embor.7400132](https://doi.org/10.1038/sj.embor.7400132) |
| Doubling time at mu 0.35–0.42 1/h | 1.65–1.98 h (derived) | from the row above | — |
| **Crabtree threshold D_crit** (glucose-limited chemostat) | 0.28 1/h — "at dilution rates between 0.025 and 0.28 1/h, ethanol and other typical fermentation products were absent"; 0.30 1/h for CBS 8066; 0.24 1/h for CEN.PK113-7D | van Hoek et al. 1998, AEM; Postma et al. 1989, AEM 55:468; Marc et al. 2013, Microb Cell Fact 12:83 | [PMC106631](https://pmc.ncbi.nlm.nih.gov/articles/PMC106631/), [10.1128/aem.55.2.468-477.1989](https://doi.org/10.1128/aem.55.2.468-477.1989), [10.1186/1475-2859-12-83](https://doi.org/10.1186/1475-2859-12-83) |
| Critical specific glucose uptake for overflow | 16.5 mC-mmol/g DCW/h (≈ 2.75 mmol glucose/g/h); ≈ 15 C-mmol/g/h (≈ 2.5 mmol/g/h) across yeast species | Marc et al. 2013, Microb Cell Fact; Hagman & Piškur 2015, PLOS ONE 10:e0116942 | [10.1186/1475-2859-12-83](https://doi.org/10.1186/1475-2859-12-83), [10.1371/journal.pone.0116942](https://doi.org/10.1371/journal.pone.0116942) |
| Yxs, respiratory (below D_crit) | 0.49 g/g at D 0.10–0.25 1/h; 0.50 → 0.47 g/g for CBS 8066 | van Hoek et al. 1998, AEM; Postma et al. 1989, AEM | [PMC106631](https://pmc.ncbi.nlm.nih.gov/articles/PMC106631/) |
| **Yxs, respiro-fermentative (above D_crit)** | 0.37 (D 0.30), 0.23 (D 0.35), 0.20 g/g (D 0.40 1/h); CBS 8066 collapses 0.47 → 0.16 g/g; 0.20 g/g in aerobic batch on 40 g/L glucose | van Hoek et al. 1998; Postma et al. 1989; Ji et al. 2016, SpringerPlus 5:503 | [PMC106631](https://pmc.ncbi.nlm.nih.gov/articles/PMC106631/), [10.1186/s40064-016-2151-3](https://doi.org/10.1186/s40064-016-2151-3) |
| Theoretical maximum ethanol yield | 0.511 g/g glucose | Mutton et al. 2019, Braz J Microbiol 50:389 | [10.1007/s42770-019-00051-z](https://doi.org/10.1007/s42770-019-00051-z) |
| **Ethanol yield, aerobic batch on 40 g/L glucose** | 0.40 g/g (0.22 g/g at 1.0 g/L glucose) | Ji et al. 2016, SpringerPlus | [10.1186/s40064-016-2151-3](https://doi.org/10.1186/s40064-016-2151-3) |
| **VHG titer** | 120.63 ± 2.38 g/L ethanol from 280 g/L total sugars in 72 h at 30 C (glycerol 10.53 ± 0.32 g/L); 101.9 g/L in a continuous ethanol-tolerant process | Tao et al. 2012, PLOS ONE 7:e31235; Ji et al. 2025, Microb Cell Fact 24:33 | [10.1371/journal.pone.0031235](https://doi.org/10.1371/journal.pone.0031235), [10.1186/s12934-025-02663-7](https://doi.org/10.1186/s12934-025-02663-7) |
| Glycerol as by-product | 7.4 ± 0.37 g/L (anaerobic batch, 1 M glucose); 7.6–9.1 g/L (wine strains); 10.5 g/L under VHG | Guadalupe-Medina 2013; Yalcin & Ozbas 2008, Braz J Microbiol 39:325; Tao et al. 2012 | [PMC3768410](https://pmc.ncbi.nlm.nih.gov/articles/PMC3768410/) |
| **RQ, purely respiratory** | ≈ 1.0 (1.0 ± 0.0 at steady state; 1.0 for the respiratory-only TM6* strain) | van Hoek 1998, AEM; Hagman, Säll & Piškur 2014, FEBS J 281:4805; Otterstedt et al. 2004 | [10.1111/febs.13019](https://doi.org/10.1111/febs.13019) |
| **RQ, respiro-fermentative** | 3.4 in aerobic batch on 2 % glucose (vs 1.0 for TM6*); 1.0 → 2.1 within 60 min of a glucose pulse | Otterstedt et al. 2004, EMBO Rep; Hagman et al. 2014, FEBS J | [10.1038/sj.embor.7400132](https://doi.org/10.1038/sj.embor.7400132) |
| Model structure of `yeast_ethanol.py` | limited respiratory capacity ("bottleneck") model | Sonnleitner & Käppeli 1986, Biotechnol Bioeng 28(6):927–937 | [10.1002/bit.260280620](https://doi.org/10.1002/bit.260280620) |
| Maximum respiratory (O2 uptake) capacity | 12 mmol O2/g DW/h, reached at D 0.38 1/h | Postma et al. 1989, AEM | [10.1128/aem.55.2.468-477.1989](https://doi.org/10.1128/aem.55.2.468-477.1989) |
| **Ethanol inhibition** | ~40 g/L gives 50 % growth inhibition (tolerance quoted to 120 g/L); "growth was barely detectable at 8 % v/v" (63 g/L); mu_max 0.0002 1/h at 11 % v/v (87 g/L); 11 % v/v "significantly inhibited" brewing strains | Ji et al. 2025, Microb Cell Fact; Sheikhi et al. 2025, FEMS Yeast Res foaf058; Yang et al. 2022, Front Microbiol 13:976321 | [10.1093/femsyr/foaf058](https://doi.org/10.1093/femsyr/foaf058), [10.3389/fmicb.2022.976321](https://doi.org/10.3389/fmicb.2022.976321) |
| Temperature and pH | growth optimum 30 C; industrial fermentation 32–35 C; best biomass and mu at pH 4.00; VHG/lab runs at pH 5.0 | Yalcin & Ozbas 2008; Basso et al. 2008; Tao et al. 2012 | [PMC3768410](https://pmc.ncbi.nlm.nih.gov/articles/PMC3768410/) |
| Diauxic growth on ethanol after glucose exhaustion | 0.06–0.11 1/h second exponential phase | Ji et al. 2016, SpringerPlus | [10.1186/s40064-016-2151-3](https://doi.org/10.1186/s40064-016-2151-3) |
| CER, peak volumetric | 40–120 mmol/L/h for a 20–50 g/L glucose aerobic batch at 5–10 g DCW/L | **EJ** — derive as RQ × OUR with OUR capped at the measured 12 mmol O2/g/h | — |

**Caution for simulator authors.** On 10–40 g/L glucose, Ji et al. 2016 report first-phase
mu up to 0.98–0.99 1/h. This is far above the Delft chemostat literature's consensus of
0.35–0.42 1/h. The difference is almost certainly an OD artifact.
Use the van Hoek / Perli / Otterstedt band for mu_max and take only the yield and diauxic numbers from Ji et al.

**Trajectory signature.** Ethanol must start rising at the same instant glucose starts
falling. There is no respiratory "induction" delay. Overflow begins when specific
glucose uptake exceeds ~2.5–2.8 mmol/g/h. At 20–50 g/L glucose, uptake exceeds that
threshold from the first minute.

RQ therefore jumps from ~1.0 to well above 1 almost
immediately. It plateaus around 2–3.5 through the glucose phase, with no delayed rise.

At Yxs 0.15–0.20 g/g, biomass rises slowly. Respiratory growth yields 0.49 g/g. The
ethanol curve rises steeply at about 0.40 g/g. Glycerol accumulates monotonically and
never falls while glucose remains. DO drops quickly early on. It recovers sharply as
soon as the cells use up the glucose, because fermentative flux drives the high uptake rate.

If the vessel is genuinely aerobic and ethanol stays below inhibitory levels, a diauxic
break follows. After a short lag, a second, much slower exponential growth phase on
ethanol starts at 0.06–0.11 1/h. RQ falls back toward 1, and biomass growth resumes at
high yield.

Ethanol appearing only after half the glucose is gone indicates an incorrect plot.
The same holds if RQ stays near 1, or biomass yield stays near 0.5 g/g on high glucose.
A glycerol trace that levels off and then falls during the glucose phase also indicates
an incorrect plot. At VHG the diauxic phase should not appear at all. At 80–130 g/L,
ethanol stops growth, and the run ends with residual sugar or a flat terminal plateau.

---

## 5. *Bacillus subtilis* / *B. licheniformis*, secreted enzyme fed-batch

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| mu_max, *B. subtilis* 168 WT, glucose batch | 0.67 ± 0.02 1/h (doubling 1.03 h) | Tännler, Decasper & Sauer 2008, Microb Cell Fact 7:19 | [10.1186/1475-2859-7-19](https://doi.org/10.1186/1475-2859-7-19) |
| Final DCW, mu-controlled fed-batch | 48 ± 0.9 g/L at mu_set 0.25 1/h; 36.3 ± 0.4 g/L at 0.4 1/h | Hiller et al. 2024, Microb Cell Fact 23:260 (surfactin fed-batch) | [10.1186/s12934-024-02531-w](https://doi.org/10.1186/s12934-024-02531-w) |
| Industrial secreted-protein titer claim for *Bacillus* hosts | 20–25 g/L | van Dijl & Hecker 2013, Microb Cell Fact 12:3 | [10.1186/1475-2859-12-3](https://doi.org/10.1186/1475-2859-12-3) |
| Best-case academic secreted enzyme titer | ~5.5 g/L alkaline cellulase (NH3-pH auxostat, Δ*rocG*) | Manabe et al. 2013, Microb Cell Fact 12:18 | [10.1186/1475-2859-12-18](https://doi.org/10.1186/1475-2859-12-18) |
| Host protease burden (why product decays late) | AprE + NprE carry > 95 % of extracellular proteolytic activity in stationary phase; 8 secreted proteases total | Harwood & Kikuchi 2022, FEMS Microbiol Rev 46(1):fuab046 | [10.1093/femsre/fuab046](https://doi.org/10.1093/femsre/fuab046) |
| Protease-deficient host effect | WB600 retains 0.32 % of wild-type extracellular protease activity; improves secreted-product stability | Wu, Lee, Tran & Wong 1991, J Bacteriol 173(16):4952–4958 | [10.1128/jb.173.16.4952-4958.1991](https://doi.org/10.1128/jb.173.16.4952-4958.1991) |
| Timing of degradation | AprX leaks to the medium on cell lysis specifically in *late stationary phase* and proteolyses the product | Kodama et al. 2007, J Biosci Bioeng 104(2):135–143 | [10.1263/jbb.104.135](https://doi.org/10.1263/jbb.104.135) |
| Magnitude of late-run product loss, wild-type host | 10–30 % of peak titer over the last 10–20 h | **EJ** — mechanism sourced, no percentage-loss-vs-time curve found | — |
| Acetate overflow in glucose fed-batch | up to 3 g/L at mu 0.4 1/h; 2.6 ± 0.3 g/L at mu 0.3 1/h; none at mu ≤ 0.25 1/h | Hiller et al. 2024, Microb Cell Fact 23:260 (surfactin fed-batch) | [10.1186/s12934-024-02531-w](https://doi.org/10.1186/s12934-024-02531-w) |
| Glucose-uptake ceiling | max metabolisable feed between mu 0.25 and 0.3 1/h; residual glucose 48.5 ± 4.3 g/L at mu 0.4 1/h | Hiller et al. 2024, Microb Cell Fact (surfactin fed-batch) | [10.1186/s12934-024-02531-w](https://doi.org/10.1186/s12934-024-02531-w) |
| Acetate is *not* fully re-consumed | *B. subtilis* lacks the glyoxylate shunt needed to use acetate as sole carbon source | Kabisch et al. 2013, Microb Cell Fact 12:72 | [10.1186/1475-2859-12-72](https://doi.org/10.1186/1475-2859-12-72) |
| Acetate vs oxygen supply | staging air 0.2 → 0.5 vvm at 24 h suppressed the 35–38 h acetate rise and raised protease 500 → 680 U/cm³ | Çalık, Çalık & Özdamar 2000, Biotechnol Bioeng 69(3):301–311 | [10.1002/(SICI)1097-0290(20000805)69:3](https://doi.org/10.1002/1097-0290(20000805)69:3%3C301::AID-BIT8%3E3.0.CO;2-4) |
| Nitrogen limitation signal | casamino acids alone → N limitation (*glnA*, *nasCDE*, *nrgAB*, *ureABC* up); NH3 + amino acids → C limitation instead | Jürgen et al. 2005, Biotechnol Bioeng | [10.1002/bit.20579](https://doi.org/10.1002/bit.20579) |
| C:N trade-off, biomass vs product | max biomass 77 g/L at 0.2 g glucose/g peptone; max product 14,500 U/mL at 0.33 g/g | Kwon et al. 2011, Bioprocess Biosyst Eng | [10.1007/s00449-011-0527-x](https://doi.org/10.1007/s00449-011-0527-x) |
| kLa and volumetric OUR, *B. licheniformis* | kLa 36–108 1/h; OUR 3.6–10.8 mmol/L/h; Yx/o = 1.40 | Çelik & Çalık 2004, Biotechnol Prog 20(2):491–499 | [10.1021/bp0342351](https://doi.org/10.1021/bp0342351) |
| Temperature | 30 C (*licheniformis* protease), 32 C (amylase), 36 C (protease optimum), 37 C (HCD *subtilis*) | Kittler et al. 2025, BMC Biotechnol 25:13; Rao 2025; Sun 2023; Klausmann 2021 | [10.1186/s12896-025-00947-9](https://doi.org/10.1186/s12896-025-00947-9) |
| pH setpoints in practice | 6.5, 7.0, 7.2 all used; the 6.8–7.2 *band* is a convention | pH 7.0 in Klausmann 2021, Hiller 2024, Kittler 2025; band itself **EJ** | [10.1186/s12934-024-02531-w](https://doi.org/10.1186/s12934-024-02531-w) |
| DO setpoint practice | ≥ 50 % (Klausmann, Hiller); > 30 % (Kittler); 25 ± 5 % (Zhang 2026) | as cited above | — |
| Exponential feed practice | F0 = (mu/Yxs + m)·Cx,batch·V0/Cs,feed; mu_set 0.075–0.4 tested, 0.1 1/h typical; 50 % w/w glucose feed | Hiller et al. 2024; Klausmann et al. 2021 | [10.1186/s12934-024-02531-w](https://doi.org/10.1186/s12934-024-02531-w) |
| Foam | surfactin-driven; foam centrifuge (2,960 rpm) plus antifoam dosed off an exhaust-gas foam sensor; 0.3 % v/v antifoam as needed | Klausmann et al. 2021; Rao et al. 2025 | [10.1007/s00253-021-11330-x](https://doi.org/10.1007/s00253-021-11330-x) |
| Sporulation as end-of-run risk | HCD fed-batch used a sporulation-deficient *spo0A* frameshift derivative to reach 88 g/L DCW | Klausmann et al. 2021, Appl Microbiol Biotechnol | [10.1007/s00253-021-11330-x](https://doi.org/10.1007/s00253-021-11330-x) |

**Trajectory signature.** The batch phase is short, with rapid growth. At mu_max ~0.67
1/h, biomass doubles in about an hour. DCW rises almost vertically for the first 6–10 h.
DO drops sharply to its setpoint, and agitation reaches its upper limit.

In the batch, acetate and acetoin spike while glucose is still in excess. Acetate reaches ~3 g/L
whenever carbon supply exceeds the uptake limit at mu ≈ 0.25–0.3 1/h.

A sharp DO spike and a rise in pH mark glucose depletion at the end of the batch.
Under carbon limitation, the culture takes up acetoin. *B. subtilis* lacks a glyoxylate
shunt, so it consumes acetate again slowly and incompletely. The acetate trace keeps a
small shoulder. Under exponential feed at mu_set 0.04–0.1 1/h, biomass rises slowly and
nearly linearly. It plateaus between 40 and 90 g/L.

Product stays flat during the batch and accumulates during feeding. Late in a wild-type
run, product levels off and falls as AprE/NprE and AprX from lysis degrade it. With
WB600/WB800, the same run gives a flat-topped product trace. This difference in product
trace is the clearest way to distinguish the hosts on a plot. Each antifoam shot causes
a step in kLa and a matching DO dip. Viscosity stays close to that of water, so power
draw tracks gas hold-up and foam independently of rheology.

---

## 6. *Penicillium chrysogenum* penicillin fed-batch (IndPenSim / Bajpai–Reuss)

**Provenance.** Rows marked "IndPenSim V2.02 source" come from the authors' own distributed simulator
(`Parameter_list.m`, `indpensim_run.m`, `indpensim_ode.m`, `fctrl_indpensim.m`, plus the two shipped
reference-batch exports). That code's header directs citation to
[Goldrick et al. 2015, J Biotechnol 193:70–82](https://doi.org/10.1016/j.jbiotec.2014.10.029)
and [Goldrick et al. 2019, Comput Chem Eng 130:106471](https://doi.org/10.1016/j.compchemeng.2019.05.037).
**This file takes no numeric parameter from Bajpai–Reuss 1980 or Birol 2002; it cites them for model structure
only.**

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Vessel and strain | 100,000 L, high-yielding industrial *P. chrysogenum*; V0 58,000 ± 500 L, peak 85.7 kL, 75.8 kL at harvest | Goldrick et al. 2015, J Biotechnol (abstract); IndPenSim V2.02 source | [10.1016/j.jbiotec.2014.10.029](https://doi.org/10.1016/j.jbiotec.2014.10.029) |
| Batch duration | 230 h standard; variable-length mode 230 + 25·N(0,1) h (≈ 180–280 h); shipped batches 230 and 243 h | IndPenSim V2.02 source (`Optimum_Batch_lenght`) | [industrialpenicillinsimulation.com](https://www.industrialpenicillinsimulation.com/) |
| Temperature / pH | setpoint 298 K (24.9 C), observed 297.4–301.2 K; pH setpoint 6.5, observed 6.11–6.77 | IndPenSim V2.02 source + reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Observed mu, trophophase** | 0.166 (1–12 h), 0.084 (12–24 h), 0.028 (24–36 h), 0.017 1/h (36–48 h) | derived from the IndPenSim reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Observed mu, idiophase** | 0.005–0.008 1/h (48–120 h), ~0 at 120–144 h, **negative (−0.001 to −0.002 1/h) after 144 h** = net lysis | derived from the IndPenSim reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| mu_max, *P. chrysogenum* DS17690, lab batch | 0.086–0.089 1/h (parent), 0.109–0.112 (sub-chemostats) → doubling 6.2–8.1 h | Douma et al. 2011, BMC Syst Biol 5:132 Table 1 | [10.1186/1752-0509-5-132](https://doi.org/10.1186/1752-0509-5-132) |
| Model rate constants | mu_x 0.41 ± 0.025 1/h (a hyphal-*extension* constant, not an observed mu); mu_p 0.041 ± 0.0025 1/h; mu_e/mu_b 0.4 | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| qP, derived | 0.013 g/g DCW/h (24–48 h) decaying to 0.004–0.006 g/g DCW/h (120–230 h); volumetric dP/dt 0.10–0.19 g/L/h | derived from the IndPenSim reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Penicillin hydrolysis** | default 0.003 1/h; pH/T form k4 = exp(B1 + B2·pH + B3·T + B4·pH² + B5·T²) with B1 −64.29, B2 −1.825, B3 0.3649, B4 0.1280, B5 −4.9496e−4 → 0.0026 1/h at pH 6.5 / 298 K | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Catabolite repression** | synthesis multiplier is a Gaussian centred at 0.002 g/L sugar, σ 0.0015 g/L: production peaks at ~2 mg/L residual sugar and is suppressed above ~6 mg/L | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **DO — no controller exists** | growth inhibited below 10 % of saturation, penicillin below 30 %; DO0 15 ± 0.5 mg/L; observed 1.0–14.6 mg/L with a dip to 3.63 mg/L at 24 h | IndPenSim V2.02 source + reference batch | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **PAA precursor and its toxicity** | start 1,400 ± 50 mg/L, APC setpoint 1,200 mg/L; **growth toxicity above 2,400 mg/L**, and below 200 mg/L synthesis stops; Y_PAA/P 187.5 mg/g P | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Titer reached** | 22.98 g/L (230 h batch) and 31.62 g/L (243 h batch); 3,781.6 kg total penicillin per batch | IndPenSim shipped reference batches | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| Biomass reached | peak 22.74 g DCW/L at 144 h, declining to 19.71 g/L at 230 h | IndPenSim reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Broth viscosity** | 4 cP at t = 0 → 81.1 cP peak at 156 h → 64.2 cP at harvest | IndPenSim reference batch export | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **kLa vs viscosity** | kLa = α·Vs^0.38·(P/V)^0.34·(η/100)^**−0.38**·(1 − oil_f^0.25), α = 85 ± 10 — kLa scales as viscosity^−0.38 | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| Rheology of filamentous broths | "generally show non-Newtonian rheological characteristics, i.e. shear thinning and thus pseudoplastic behaviour"; dispersed mycelia give the highest viscosity and lowest OTR, pellets the lowest viscosity but anoxic cores | Meyer, Cairns et al. 2021, Fungal Biol Biotechnol 8:8 | [10.1186/s40694-021-00115-6](https://doi.org/10.1186/s40694-021-00115-6) |
| Sugar feed schedule | 8 → 15 → 30 → 75 → 150 L/h peak over 20–24 h, cut to 30 L/h at 24.2 h, ramp 37 → 90, taper to 30 L/h; feed sugar 600 g/L, soybean oil 1,000 g/L at 22–35 L/h | IndPenSim V2.02 source + reference batch | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| **Public dataset** | 100 batches, ~2.5 GB, CC BY 4.0: 1–30 recipe-driven, 31–60 operator-controlled, 61–90 APC via Raman, 91–100 faulted. Raman channel 2,200 wavenumbers over 201–2,400 cm⁻¹ | Goldrick, Mendeley Data | [10.17632/pdnjz7zz5x.1](https://doi.org/10.17632/pdnjz7zz5x.1) |
| Built-in fault library | 8 types: aeration, back-pressure, substrate feed, base flow, coolant flow, all-of-the-above, **temperature-sensor drift (+0.4 K ramp)**, **pH-sensor drift (+0.1 ramp)** | IndPenSim V2.02 source | [IndPenSim source](https://www.industrialpenicillinsimulation.com/) |
| Bajpai & Reuss 1980 (model structure) | J Chem Technol Biotechnol 30:332–344; Contois growth + substrate-inhibited product formation + O2 limitation on both. **No numeric parameters** | Bajpai & Reuß 1980 | [10.1002/jctb.503300140](https://doi.org/10.1002/jctb.503300140) |
| Birol, Ündey & Çinar 2002 PenSim (model structure) | Comput Chem Eng 26:1553–1565. **No numeric parameters.** The "120,000 L" vessel size often quoted for PenSim has no source in this file | Birol et al. 2002 | [10.1016/S0098-1354(02)00127-8](https://doi.org/10.1016/S0098-1354(02)00127-8) |
| Industrial titers of 40–70 g/L | not supported — only 22.98 and 31.62 g/L have a source here | **EJ**, and treat higher figures as folklore | — |
| "Trophophase = 40–50 h" | reference batch shows growth essentially finished by ~48 h (mu < 0.008 1/h), operational feed cut at 24 h | **EJ** rounding, not a quoted value | — |
| A DO setpoint of 20–40 % | IndPenSim has no DO controller; DO is a free variable driven by the aeration/pressure/agitation recipe | **EJ** — a modelling choice, not an IndPenSim parameter | — |

**Trajectory signature.** The biomass trace identifies the process. Biomass grows
exponentially from ~0.5 g/L for the first day (mu 0.08–0.17 1/h, doubling in 4–9 h).
At 24 h, the sugar feed drops from its 150 L/h peak to 30 L/h, creating a visible bend.
Growth then slows toward a plateau near 22–23 g DCW/L between 120 and 145 h.

The trophophase is effectively over by two days. The run continues for another eight days.

After the plateau, biomass loses ~3 g/L over the last 90 h as hyphae vacuolate and
autolyze. A penicillin plot with biomass rising monotonically through harvest indicates
an error. Penicillin stays at zero for the first 24–36 h. It then rises almost linearly
at 0.10–0.19 g/L/h through the idiophase to 23–32 g/L. It levels off in the final 20–30 h
as first-order hydrolysis and shrinking productive biomass match synthesis.

Residual sugar falls to about 1 mg/L within the first day and stays there. Synthesis peaks
at ~2 mg/L sugar. Increasing the feed causes catabolite repression without raising titer.
The substrate needs a log axis or a feed-rate plot to be visible.

Viscosity rises from ~4 cP to near 80 cP around 155 h, then falls with lysis. Because
kLa scales as viscosity^−0.38, DO varies inversely with viscosity and drops sharply at
peak growth. Steps in aeration and head pressure counter that drop without a
DO controller.

Volume rises toward 85 kL, then falls in a sawtooth pattern. From 100 h, 4,000 L/h
discharge pulses remove broth every ~20 h. Volume, weight, and any mass-basis yield
show sharp notches. Concentration plots show none of these notches.

---

## 7. Measurement error, sensors, sampling and sensor pathologies

### 7a. Offline assay precision

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| OD600 comparability | "cannot be compared between instruments without a standardized calibration protocol" | Beal et al. 2020, Commun Biol | [10.1038/s42003-020-01127-5](https://doi.org/10.1038/s42003-020-01127-5) |
| OD600 non-linearity / dilution threshold | above ~0.5 absorbance units in a 1 cm cuvette the response is non-linear and dilution is required | SBT Instruments knowledge base, 2025 (vendor) | [sbtinstruments.com](https://sbtinstruments.com/knowledge/understanding-od600) |
| OD600 single-reading CV including dilution error | 2–5 % (one dilution step), 4–8 % (two or more) | **EJ** — Beal gives fold-variation and replicate-set CVs, not a per-reading CV | — |
| Dry cell weight, gravimetric | CV ~3–5 % | Del Hierro et al. 2026, Biotechnol Bioeng 123(9):2389–2405 (citing Kiviharju 2007) | [10.1002/bit.70266](https://doi.org/10.1002/bit.70266) |
| Protein A HPLC mAb titer | intermediate precision 3.0 % RSD; accuracy 99.2 % recovery; linearity R² = 1.00 | Cernosek et al. 2024, J Chromatogr B | [10.1016/j.jchromb.2024.124205](https://doi.org/10.1016/j.jchromb.2024.124205) |
| YSI 2900C enzymatic glucose | accuracy "2 % or 2.0 mg/dL, whichever is greater"; range 5–900 mg/dL; within-run CV < 2 %; linearity acceptance ± 5 % | YSI/Xylem 2024 spec sheet XA00274 and comparability white paper | [spec sheet](https://www.ysi.com/File%20Library/Documents/Specification%20Sheets/YSI-2900C-Biochemistry-Analyzer-Specification-Sheet.pdf) |
| Cedex Bio HT IgG titer vs Protein A HPLC | coefficient of variation < 6 % versus HPLC over an 18-day run, two instruments in separate buildings | Roche CustomBiotech Cedex Bio / Bio HT product brochure | [brochure PDF](https://custombiotech.roche.com/content/dam/acadia/brochure/665/22/CustomBiotech_Cedex_Bio_and_Bio_HT_Analyzer_ProductBrochure.pdf) |
| **Automated vs manual cell counting** | repeatability 5.1–8.4 % RSD (automated) vs 2.2–22.3 % (haemocytometer); intermediate precision across 3 analysts 2.2–4.4 % vs 13.2–19.4 % | Desclaux et al. 2026, Biotechnol Rep | [10.1016/j.btre.2026.e00974](https://doi.org/10.1016/j.btre.2026.e00974) |
| Viability precision | automated 1.4–8.4 % RSD, manual 0.5–16.9 % over 50–100 % viability; acceptance < 10 % | Desclaux et al. 2026, Biotechnol Rep | [10.1016/j.btre.2026.e00974](https://doi.org/10.1016/j.btre.2026.e00974) |

### 7b. Online sensor characteristics

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Optical DO accuracy (Hamilton VisiFerm DO Arc) | 1 ± 0.05 %-vol; 21 ± 0.2 %-vol; 50 ± 0.5 %-vol at 25 C | Hamilton spec sheet REF 243666-111 | [PDF](https://www.geass.com/wp-content/uploads/filebase/hamilton/elettrodi_industriali_hamilton/Scheda-tecnica-elettrodo-industriale-Hamilton-243666-111.pdf) |
| **Optical DO drift** | < 1 % per week at room temperature | Hamilton spec sheet REF 243666-111 | [PDF](https://www.geass.com/wp-content/uploads/filebase/hamilton/elettrodi_industriali_hamilton/Scheda-tecnica-elettrodo-industriale-Hamilton-243666-111.pdf) |
| Electrochemical probe behaviour generally | "prone to signal drift, fouling, and sensitivity to temperature, pressure, and medium composition, which increases the need for frequent calibration" | Cui et al. 2025, Sensors 26(1):10 (review) | [10.3390/s26010010](https://doi.org/10.3390/s26010010) |
| **pH drift from steam sterilisation** | "Steam sterilization can cause the potential of glass membranes to change by up to 15 mV (~0.25 pH units)"; the glass membrane, not the reference, dominates | Saucedo et al. 2011, Biotechnol Prog 27(3):885–890 | [10.1002/btpr.598](https://doi.org/10.1002/btpr.598) |
| Post-sterilisation recalibration practice | calibrate in buffers → autoclave → recalibrate from an offline sample; even so "pH offsets of up to 0.3 between sites and plants have been shown to exist, and cannot be detected using the equipment which caused them" | Eppendorf Application Note 363 (Roche Pharma Tech Dev), 2018 | [PDF](https://www.eppendorf.com/product-media/doc/en/357425/Fermentors-Bioreactors_Application-Note_363_GA-gas-analyzer_pH-Sensor-Recalibration-Based-Exhaust-CO2-Concentration-Bioprocess-Transfer-Scaling.pdf) |
| Temperature *measurement* tolerance, Pt100 Class A (IEC 60751) | ± (0.15 + 0.002·abs(t)) C → ± 0.22 C at 37 C (Class B: ± (0.3 + 0.005·t)) | JUMO, RTD accuracy class per IEC 60751 | [jumo.group](https://www.jumo.group/nl/en/about-us/blog/pt100-accuracy-class) |
| Temperature *control* accuracy at setpoint | ± 0.1–0.3 C | **EJ** — no bioreactor vendor publishes a control-accuracy figure; the Pt100 row is the defensible measurement-side bound | — |

### 7c. Sampling practice

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| Day-shift clustering of manual sampling | "Manual sampling… becomes difficult during nights, weekends or long cultivations"; "Samples are taken when trained staff are available, not always when the process reaches the most relevant phase"; depends on "shift schedules, reactor access" | bbi-biotech, automated bioreactor sampling (vendor) | [bbi-biotech.com](https://bbi-biotech.com/en/bioreactor-sampling/automated-sampling/) |
| Mammalian fed-batch offline cadence | daily: VCD, viability, nutrients and metabolites, mAb titer | Goh et al. 2019, Bioprocess Biosyst Eng 43(3):483–493 | [10.1007/s00449-019-02242-2](https://doi.org/10.1007/s00449-019-02242-2) |
| Microbial offline cadence of every 1–4 h | — | **EJ** — shift dependence is sourced, an hourly microbial baseline is not | — |

### 7d. Sensor pathology signatures

| Parameter | Value / range | Source | DOI / URL |
|---|---|---|---|
| **Fault taxonomy with generating equations** | drift S=f(t)+η+i(t) with i(t)=i(t−1)+α; bias/hard-over S=f(t)+η+α; spike S=f(t)+η+α(t) at t = n·τ, τ ≥ 2; erratic/precision-degradation α ~ N(0, δα²) with δα² ≫ δη²; stuck S = α (constant); data loss (null). Intensities swept 0.1–1.0 | Saeed et al. 2021, Sensors 21(2):617 | [10.3390/s21020617](https://doi.org/10.3390/s21020617) |
| Process-industry fault classes | "Gross errors usually occur with actuators and sensors. These could be due to a fixed failure, a constant bias (positive or negative) or an out-of-range failure." Noise is explicitly outside the fault set | Venkatasubramanian et al. 2003, Comput Chem Eng 27:293–311 | [10.1016/S0098-1354(02)00160-6](https://doi.org/10.1016/S0098-1354(02)00160-6) |
| Bioreactor FDD, simulated abrupt faults | step fault of 2 g/L on the biomass/turbidity sensor at 15 h; 1 g/L on the CO2 probe at 25 h; simultaneous faults at 20 h; classes named malfunction, complete failure, polarization failure, drift failure, precision decline | Meneses-Martínez et al. 2026, Sensors 26(4):1095 | [10.3390/s26041095](https://doi.org/10.3390/s26041095) |
| **DO probe bubble spikes** | bubble impacts contact the tip for "less than 20 seconds" (typically 0–5, 10 or 15 s); adhering bubbles > 20 s; both produce "oxygen spikes or drops" that drive oscillating gas supply. Mitigation is a rate-of-change threshold with a configurable hold of 1–300 s | Broadley-James Corp., US 11,137,354 B2, 2021 | [patent](https://patents.google.com/patent/US11137354B2/en) |
| **DO probe fouling bias** | 0.6–0.8 mg/L in prior work, 1.0 mg/L in this study (individual procedures 1.7 and 0.35 mg/L); clean-sensor negative bias 0.27–0.51 mg/L; detection threshold 0.3 mg/L; optical more affected than electrochemical | Samuelsson, Björk, Zambrano & Carlsson 2018, Water Sci Technol 78(5):1034–1044 | [10.2166/wst.2018.350](https://doi.org/10.2166/wst.2018.350) |
| Ready-made drift fixtures | IndPenSim ships a temperature-sensor drift fault (+0.4 K ramp) and a pH-sensor drift fault (+0.1 ramp) — see §6 | IndPenSim V2.02 source | [industrialpenicillinsimulation.com](https://www.industrialpenicillinsimulation.com/) |

A pH **flatline** is the "stuck" fault in Saeed et al.'s taxonomy (S = α, a constant).
It is the only pathology that noise models do not produce by accident. Every healthy
pH trace has base-pulse sawteeth and ±0.02 controller wobble. A flatline fixture must
hold the mean and suppress both of those features.

A DO **spike** fixture should follow the patent's shape. It uses sub-20-second
excursions at irregular intervals, large enough to drive the cascade. Gaussian outliers
do not model this shape. A DO **drift** fixture should ramp slowly by about 0.3–1.0 mg/L
over days. This gradual change represents the fouling bias that Samuelsson et al. measured.

### Implemented vessel and measurement assumptions

These assumptions date to 2026-09-18.

Recipe scale is vessel capacity. Microbial families start at 60% capacity. CHO starts
at 50%, leaving room for the 7%/day feed arm through day 14. The CHO model records working
volume once, immediately before the first nutrient feed. It uses this volume for nutrient
percentages, so later doses do not compound as the broth expands. The cumulative bolus
percentage and its empirical osmolality term use the same fixed reference volume.

Glucose correction targets broth concentration independently. It accounts for dilution
by both nutrient stock and the glucose shot.

Evaporation is an **engineering estimate** of 0.0001 of current working volume per hour
(about 0.24% per day). It removes only solvent. Nonvolatile masses stay in the vessel.
The model treats neither humidity nor heat transfer. The balance reports the cumulative
volume that evaporates and the estimate it uses.

Capacity checks and the reported transient maximum include instantaneous boluses and
continuous feed and base additions before evaporation. Simultaneous losses cannot
conceal overflow.

The controlled DO, pH and temperature probes use `reading = true state + signed offset`.
Feedback acts on that reading, so a displayed setpoint can coexist with an offset true
state. Run offsets retain the seeded standard deviations of 0.8 percentage points of air
saturation, 0.01 pH, and 0.12 C, respectively. Temperature follows the ramped command with
first-order vessel response. The model adds no periodic command disturbance.

Sampling removes broth and its carbon inventory, including the final harvest sample.
It adds no artificial DO spike. B17's late pathology remains an observation-only offset.

Online measurement uncertainty separates fixed accuracy, white noise, quantization, and
bounded random-walk drift. The drift walk changes by a normal increment with standard
deviation `0.08 * sqrt(elapsed hours)`. The simulator clips it to [-1, 1] before it
multiplies each metric's drift budget. The walk has no whole-run sinusoidal period.
The document labels these settings as engineering assumptions, independent of vendor guarantees.

DO errors use percentage points of **air saturation**. Off-gas O2 and CO2 errors use
percentage points of gas volume fraction. The Hamilton %-vol specification above does
not give a direct uncertainty budget for DO in air saturation.

`Sampled Volume (L)` is a precise cumulative record of withdrawals. The simulator
exports it without sensor noise or scale-dependent quantization. CSV serialization
provides five decimal places. The balance provenance explicitly distinguishes the
modeled withdrawal record from the vessel-volume sensor.

Vessel volume retains 0.02% relative white noise and up to 0.1% fixed relative accuracy
error. It also retains scale-dependent resolution (1 L at 2,000 L capacity). The
cumulative record therefore shows a 0.05 L withdrawal. It makes no claim about resolving
that withdrawal in the 2,000 L vessel-volume trace.

Pichia's DO cascade uses a 0.05 h probe filter and a 0.005/h downward output slew limit.
These engineering controller settings retain transfer capacity through starvation and
methanol adaptation. Upward slew remains 0.3/h. Minimum agitation and airflow stay the same.

Tests used the two worst baseline physical-DO sentinel seeds. The shorter filter alone
and slower unwind alone each failed the 5% requirement. Together they removed time below
5%. The numerical and controller event clocks and biological rates stay the same.

CHO's downward DO output slew is 0.003/h, retaining oxygen-transfer capacity during
nutrient depletion before the next daily bolus. Its upward slew, filter and PI gains
remain unchanged. This engineering controller setting preserves the physical post-bolus
OUR increase and DO dip while preventing depletion-induced actuator unwinding from
causing oxygen starvation. The nutrient-feed DoE remains 3/5/7% of feed-start volume per
day; controller failure is not hidden by changing nutrient availability.
