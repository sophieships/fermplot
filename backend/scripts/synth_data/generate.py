"""CLI entrypoint for v0.2 synthetic bioprocess fixture generation."""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

from scripts.synth_data.campaign_factory import build_campaign, generated_campaign_names
from scripts.synth_data.models import CampaignRecipe, RunRecipe
from scripts.synth_data.simulator import simulate_campaign, simulate_recipe
from scripts.synth_data.studies.sidecar import post_generation

CAMPAIGN_DIR = Path(__file__).with_name("campaigns")


def main() -> None:
    """Run the synthetic data generator."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", help="Generate one named recipe.")
    parser.add_argument("--campaign", help="Generate a campaign recipe.")
    parser.add_argument("--seed", type=int, default=42, help="Seed for single-recipe generation.")
    parser.add_argument("--out", type=Path, required=False, default=Path("sample-data/v2"))
    parser.add_argument("--list", action="store_true", help="List bundled campaigns and exit.")
    args = parser.parse_args()

    if args.list:
        for name in generated_campaign_names():
            print(name)
        for path in sorted(CAMPAIGN_DIR.glob("*.toml")):
            print(path.stem)
        return

    base_recipe = RunRecipe(seed=args.seed)
    if args.campaign:
        campaign = _load_campaign(args.campaign)
        artifacts = simulate_campaign(campaign, base_recipe, args.out)
        sidecar = post_generation(campaign.name, args.out, artifacts)
        if sidecar is not None:
            print(f"wrote {sidecar}")
    else:
        recipe = base_recipe.model_copy(update={"name": args.recipe or base_recipe.name})
        artifacts = [simulate_recipe(recipe, args.out)]

    for artifact in artifacts:
        print(f"wrote {artifact.csv_path}")
        print(f"wrote {artifact.truth_path}")


def _load_campaign(name: str) -> CampaignRecipe:
    path = CAMPAIGN_DIR / f"{name}.toml"
    if name in generated_campaign_names():
        return build_campaign(name)
    if not path.exists():
        raise SystemExit(f"Unknown campaign {name!r}. Use --list to inspect bundled campaigns.")
    payload = tomllib.loads(path.read_text())
    return CampaignRecipe.model_validate(payload)


if __name__ == "__main__":
    main()
