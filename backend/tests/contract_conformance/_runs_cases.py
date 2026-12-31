from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    FactorDefinition,
    Run,
    RunTemplate,
    Vessel,
)


def missing_setup_target(body, study):
    design = body.get("experiment")
    targets = [row["assignment"] for row in body.get("runs", []) if row.get("assignment")]
    with Session(study.engine) as db:

        def missing(model, identifier, parent=None):
            row = db.get(model, identifier)
            return (
                row is None
                or row.workspace_id != DEVELOPMENT_SANDBOX_ID
                or (parent is not None and str(row.experiment_id) != parent)
            )

        for source in [body["source"], *(target.get("source") for target in targets)]:
            if source and missing(Run if source["kind"] == "run" else RunTemplate, source["id"]):
                return True
        if design:
            parent = design["id"]
            return missing(Experiment, parent) or any(
                missing(ExperimentDesignUnit, target["unit_id"], parent)
                or (target["vessel_id"] is not None and missing(Vessel, target["vessel_id"]))
                or any(
                    missing(FactorDefinition, value["factor_id"], parent)
                    for value in target.get("values", [])
                )
                for target in targets
            )
        return False
