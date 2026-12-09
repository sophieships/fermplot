"""Generated campaign recipes for synthetic company-history corpora."""

from __future__ import annotations

from app.db.corpus.manifest import SITE_TIMEZONES
from scripts.synth_data.models import AnomalyProfile, CampaignRecipe, CampaignRun, PathologySpec

SCALES_L = [2.0, 15.0, 250.0, 2000.0]
PROGRAMS = [
    {
        "program": "FP-ECP-101",
        "model_key": "ecoli_recombinant",
        "organism": "E. coli BL21(DE3)",
        "product": "recombinant enzyme FP-101",
        "duration_h": 48.0,
        "dt_h": 0.05,
        "feed_start_h": 7.0,
        "induction_h": 14.0,
    },
    {
        "program": "FP-PLD-202",
        "model_key": "ecoli_recombinant",
        "organism": "E. coli K-12",
        "product": "plasmid DNA FP-202",
        "duration_h": 36.0,
        "dt_h": 0.05,
        "feed_start_h": 6.0,
        "induction_h": 13.0,
    },
    {
        "program": "FP-MAB-310",
        "model_key": "cho_fed_batch",
        "organism": "CHO-K1",
        "product": "monoclonal antibody FP-310",
        "duration_h": 336.0,
        "dt_h": 0.25,
        "feed_start_h": 72.0,
        "induction_h": 72.0,
    },
    {
        "program": "FP-MAB-411",
        "model_key": "cho_fed_batch",
        "organism": "CHO-DG44",
        "product": "bispecific antibody FP-411",
        "duration_h": 312.0,
        "dt_h": 0.25,
        "feed_start_h": 72.0,
        "induction_h": 72.0,
    },
    {
        "program": "FP-KOM-510",
        "model_key": "pichia_methanol",
        "organism": "Komagataella phaffii",
        "product": "secreted protein FP-510",
        "duration_h": 120.0,
        "dt_h": 0.1,
        "feed_start_h": 12.0,
        "induction_h": 44.0,
    },
    {
        "program": "FP-KOM-512",
        "model_key": "pichia_methanol",
        "organism": "Pichia pastoris MutS",
        "product": "glycoprotein FP-512",
        "duration_h": 132.0,
        "dt_h": 0.1,
        "feed_start_h": 14.0,
        "induction_h": 48.0,
    },
    {
        "program": "FP-YEA-610",
        "model_key": "yeast_ethanol",
        "organism": "Saccharomyces cerevisiae",
        "product": "ethanol FP-610",
        "duration_h": 48.0,
        "dt_h": 0.05,
        "feed_start_h": 8.0,
        "induction_h": 8.0,
    },
    {
        "program": "FP-YEA-620",
        "model_key": "yeast_ethanol",
        "organism": "Saccharomyces cerevisiae",
        "product": "isobutanol FP-620",
        "duration_h": 60.0,
        "dt_h": 0.05,
        "feed_start_h": 10.0,
        "induction_h": 10.0,
    },
    {
        "program": "FP-BAC-710",
        "model_key": "bacillus_secreted",
        "organism": "Bacillus subtilis",
        "product": "secreted enzyme FP-710",
        "duration_h": 72.0,
        "dt_h": 0.05,
        "feed_start_h": 10.0,
        "induction_h": 18.0,
    },
    {
        "program": "FP-BAC-720",
        "model_key": "bacillus_secreted",
        "organism": "Bacillus licheniformis",
        "product": "protease FP-720",
        "duration_h": 84.0,
        "dt_h": 0.05,
        "feed_start_h": 12.0,
        "induction_h": 20.0,
    },
    {
        "program": "FP-PEN-810",
        "model_key": "penicillium_penicillin",
        "organism": "Penicillium chrysogenum",
        "product": "penicillin FP-810",
        "duration_h": 220.0,
        "dt_h": 0.2,
        "feed_start_h": 32.0,
        "induction_h": 72.0,
    },
    {
        "program": "FP-PEN-820",
        "model_key": "penicillium_penicillin",
        "organism": "Penicillium rubens",
        "product": "beta-lactam FP-820",
        "duration_h": 196.0,
        "dt_h": 0.2,
        "feed_start_h": 30.0,
        "induction_h": 68.0,
    },
]


def build_campaign(name: str) -> CampaignRecipe:
    """Build a bundled generated campaign."""
    if name == "company_history_preview":
        return _build_company_history(name, run_count=12)
    if name == "company_history_1k":
        return _build_company_history(name, run_count=1000)
    if name == "alpha_studies":
        # Imported here: the studies package reads PROGRAMS from this module.
        from scripts.synth_data.studies.recipes import build_alpha_studies

        return build_alpha_studies()
    raise ValueError(f"Unknown generated campaign {name!r}")


def generated_campaign_names() -> list[str]:
    """Return generated campaign names."""
    return ["alpha_studies", "company_history_1k", "company_history_preview"]


def _build_company_history(name: str, run_count: int) -> CampaignRecipe:
    runs: list[CampaignRun] = []
    sites = tuple(SITE_TIMEZONES)
    for idx in range(run_count):
        program = PROGRAMS[idx % len(PROGRAMS)]
        program_name = program["program"]
        model_key = program["model_key"]
        base_feed_start_h = program["feed_start_h"]
        base_induction_h = program["induction_h"]
        if not isinstance(program_name, str) or not isinstance(model_key, str):
            raise ValueError(f"Expected text for program and model_key in {program!r}")
        if not isinstance(base_feed_start_h, (int, float)) or not isinstance(
            base_induction_h, (int, float)
        ):
            raise ValueError(f"Expected numbers for feed_start_h and induction_h in {program!r}")
        site = sites[(idx // len(PROGRAMS)) % len(sites)]
        scale_l = SCALES_L[(idx // (len(PROGRAMS) * len(sites))) % len(SCALES_L)]
        anomaly_profile = _anomaly_profile(idx)
        seed = 300_000 + idx + 1
        run_number = idx + 1
        run_name = f"{program_name.lower()}_{site.split()[0].lower()}_{run_number:04d}"
        pathologies = _pathologies(run_number, anomaly_profile)
        tags = [
            "company_history",
            model_key,
            anomaly_profile,
            f"scale_{int(scale_l)}l",
            site.lower().replace(" ", "_"),
        ]
        feed_start_h = base_feed_start_h * (0.94 + 0.012 * (idx % 9))
        induction_h = base_induction_h * (0.95 + 0.01 * ((idx + 3) % 9))
        if base_induction_h >= base_feed_start_h:
            # Independent jitters can put induction before feed start when base hours tie
            # (#549); clamp to keep the program's ordering.
            induction_h = max(induction_h, feed_start_h)
        overrides = {
            **program,
            "name": run_name,
            "seed": seed,
            "site": site,
            "scale_l": scale_l,
            "operation_mode": "fed_batch",
            "anomaly_profile": anomaly_profile,
            "sampling_profile": "company_history",
            "run_start_day": (idx * 17) % 730,
            "tags": tags,
            "feed_start_h": feed_start_h,
            "induction_h": induction_h,
        }
        runs.append(
            CampaignRun(
                name=run_name,
                seed=seed,
                corpus_run_key=f"company_history:{run_number:04d}",
                recipe=model_key,
                overrides=overrides,
                pathologies=pathologies,
            )
        )
    return CampaignRecipe(name=name, runs=runs)


def _anomaly_profile(idx: int) -> AnomalyProfile:
    bucket = idx % 100
    if bucket < 65:
        return "normal"
    if bucket < 85:
        return "process_development"
    if bucket < 95:
        return "underperforming"
    return "pathology"


def _pathologies(run_number: int, anomaly_profile: AnomalyProfile) -> list[PathologySpec]:
    if anomaly_profile != "pathology":
        return []
    selector = run_number % 4
    if selector == 0:
        return [
            PathologySpec(
                kind="spike",
                metric="DO (%)",
                start_h=18.0,
                magnitude=28.0,
                expected_rule="spike",
            )
        ]
    if selector == 1:
        return [
            PathologySpec(
                kind="flatline",
                metric="pH",
                start_h=24.0,
                duration_h=8.0,
                value=7.0,
                expected_rule="flatline",
            )
        ]
    if selector == 2:
        return [
            PathologySpec(
                kind="range_excursion",
                metric="Temperature (C)",
                start_h=10.0,
                duration_h=4.0,
                value=42.0,
                expected_rule="range",
            )
        ]
    return [PathologySpec(kind="dropout", metric="DO (%)", start_h=30.0, duration_h=4.0)]
