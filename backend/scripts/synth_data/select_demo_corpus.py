"""Select six diverse existing synthetic runs per program without regenerating observations."""

import argparse
import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.fingerprint import entry_fingerprint, manifest_fingerprint_payload
from app.db.corpus.loader import read_manifest
from app.db.corpus.manifest import SyntheticRunManifest


def select_entries(entries: list[dict]) -> list[dict]:
    """Select six runs per program, greedily covering sites, scales and simulation profiles."""
    programs = defaultdict(list)
    for entry in entries:
        if not entry["program"]:
            raise ValueError("Company history entries require a program")
        programs[entry["program"]].append(entry)
    selected = []
    for program, candidates in sorted(programs.items()):
        if len(candidates) < 6:
            raise ValueError(f"{program} has fewer than six source runs")
        candidates = sorted(candidates, key=lambda item: item["corpus_run_key"])
        seen = set()
        for _ in range(6):

            def coverage(item):
                return {
                    (field, str(item[field])) for field in ("site", "scale_l", "anomaly_profile")
                }

            choice = max(candidates, key=lambda item: len(coverage(item) - seen))
            selected.append(dict(choice))
            seen.update(coverage(choice))
            candidates.remove(choice)
    return sorted(selected, key=lambda item: item["corpus_run_key"])


def write_subset(source: Path, destination: Path) -> list[dict]:
    """Copy verified original artifacts and write an independently fingerprinted subset manifest."""
    selected = select_entries(read_manifest(source))
    if len(selected) != 72:
        raise ValueError("The alpha subset requires twelve programs with six runs each")
    destination.mkdir(parents=True, exist_ok=False)
    models = []
    for entry in selected:
        for field, checksum in (("csv_path", "csv_sha256"), ("truth_path", "truth_sha256")):
            relative = entry[field]
            if relative is None:
                continue
            artifact = (source.parent / relative).resolve()
            artifact.relative_to(source.parent.resolve())
            if hashlib.sha256(artifact.read_bytes()).hexdigest() != entry[checksum]:
                raise ValueError(f"Source checksum differs for {relative}")
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(artifact, target)
        entry.update(corpus_name="company_history_alpha_72", expected_run_count=len(selected))
        model = SyntheticRunManifest.model_validate(entry)
        model.entry_fingerprint = entry_fingerprint(model)
        models.append(model)
    fingerprint = canonical_digest(
        [manifest_fingerprint_payload(model) for model in models], ASCII_COMPACT
    )
    for model in models:
        model.corpus_fingerprint = fingerprint
    path = destination / "manifest.jsonl"
    path.write_text("".join(model.model_dump_json() + "\n" for model in models))
    return read_manifest(path)


def main() -> None:
    """Build a reviewable 72-run alpha subset from the retained full company corpus."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    entries = write_subset(args.manifest, args.out)
    print(
        json.dumps(
            {
                "manifest": str(args.out / "manifest.jsonl"),
                "runs": len(entries),
                "programs": sorted({entry["program"] for entry in entries}),
                "corpus_fingerprint": entries[0]["corpus_fingerprint"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
