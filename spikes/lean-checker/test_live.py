"""Run in the isolated API test checkout, with only seeded experiment data."""

import json
import os
import subprocess
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    ActivePilotCataloguePlan,
    AnalysisResult,
    PilotCatalogueRegistration,
    Run,
    ScientificInputManifest,
)
from app.services.effects.retained import equipment, read
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests import analysis_plan_fixtures, retained_execution_fixtures
from tests.response_fixtures import _versions
from tests.source import snapshot
from tests.test_study_effects_equipment_api import _body, _effects, _post, _setting

study = analysis_plan_fixtures.study
scalar_fixture = retained_execution_fixtures.scalar_fixture


def _source(study):
    engine = study.engine.execution_options(isolation_level="REPEATABLE READ")
    with Session(engine) as db:
        return snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)


def _observe(monkeypatch):
    trace = {}
    fitted = None
    prepare, fit = read.prepare_effects_design, read.fit_effects_design

    def admit(*args, **kwargs):
        assert "members" not in trace
        design = prepare(*args, **kwargs)
        trace["members"] = {u.unit_id: [str(r.id) for r in u.runs] for u in design.units}
        return design

    def measure(selection, values, *args, **kwargs):
        nonlocal fitted
        assert fitted is None
        answer = fit(selection, values, *args, **kwargs)
        p = fitted = answer.predictor
        trace.update(
            units=[(u.unit_id, u.levels, v) for u,v in zip(selection.units,values,strict=True)],
            matrix=p.fit.x.tolist(), centered=p.fit.y.tolist(), origin=p.fit.origin,
            df=p.fit.df,
            coding={k: (str(c.center), str(c.half_range)) for k,c in p.design.coding.items()},
        )
        return answer

    equipment_check = equipment.check_equipment_setting

    def evaluate(predictor, limits, setting, *, half_widths, execution_block):
        constraint, = limits
        assert predictor is fitted is constraint.predictor
        assert execution_block is None and "applied" not in trace
        trace.update(applied=constraint.limit.model_dump(mode="json"),
                     widths=dict(half_widths), values=dict(setting), critical=constraint.critical)
        return equipment_check(predictor, limits, setting, half_widths=half_widths, execution_block=None)

    monkeypatch.setattr(equipment,"check_equipment_setting",evaluate)
    monkeypatch.setattr(read, "prepare_effects_design", admit)
    monkeypatch.setattr(read, "fit_effects_design", measure)
    return trace


def _capture(study, monkeypatch, name, center, width):
    before = _source(study)
    info = _effects(study)
    setting = _setting(info, **{k:(v,width) for k,v in zip("ABC",center,strict=True)})
    req = _body(info,setting=setting)
    with monkeypatch.context() as patch:
        trace = _observe(patch)
        start = perf_counter()
        result = _post(study,req)
        elapsed = perf_counter() - start
    assert before == _source(study)
    estimate = result["result"]["center"]["estimate"]
    unit = info["responses"][0]["output_unit"]
    script = (
        'import {formatMeasurement as fmt} from "../frontend/src/lib/format-measurement.ts";'
        f"console.log(fmt({json.dumps(estimate)}, {json.dumps(unit['symbol'])}))"
    )
    text = subprocess.check_output(["bun","-e",script], text=True).strip()
    record = {"source":before,"trace":trace,"request":req,"result":result,"display":text,"seconds":elapsed,
              "unit":unit,"factors":info["factor_ids"]}
    (Path(os.environ["FERM_OUT"])/f"{name}.json").write_text(json.dumps(record))


@pytest.mark.integration
@pytest.mark.parametrize("study", [("box-behnken","minimize")], indirect=True)
def test_capture(study,monkeypatch):
    target = _versions(study.client,study.experiment_id)["Peak"]["id"]
    def plan(value, side="upper"):
        doc = {"schema_version":1,"effects_model":"full_quadratic",
               "response_limits":[{"response_id":target,side:value}]}
        study.write("PUT","/analysis-plan",{"document":doc})

    center = ("1.95","0.35","3.75")
    def check(name,point=center,width="0.1"):
        _capture(study,monkeypatch,name,point,width)

    plan(5.8)
    analysis_plan_fixtures.refresh_effects_reference(study,"F")
    with Session(study.engine) as db:
        db.get_one(Run, study.run_ids[0]).data_revision += 1
        with pytest.raises(ValueError, match="stale or inconsistent"):
            snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)
        db.rollback()
    row = _source(study)["runs"][0]
    with Session(study.engine, autoflush=False) as db:
        manifest = db.get_one(ScientificInputManifest, UUID(row["manifest"]))
        manifest.context = {**manifest.context, "resolver_exclusions":{"result_censored":1}}
        with pytest.raises(ValueError, match="unavailable retained scalar"):
            snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)
        db.rollback()
        for field, value in [
            ("plan_approval_digest", "0"*64),
            ("catalogue_digest", "0"*64),
            ("analysis_run_id", UUID(int=0)),
        ]:
            result = db.get_one(AnalysisResult, UUID(row["result"]))
            setattr(result, field, value)
            with pytest.raises(ValueError, match="stale or inconsistent"):
                snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)
            db.rollback()
        pilot = db.scalar(select(PilotCatalogueRegistration).join(ActivePilotCataloguePlan))
        metric = manifest.context["spec"]["input"]["metric_id"]
        pilot.plan = {**pilot.plan, "metrics": [
            {**a, "metric_id": str(UUID(int=0))} if a["metric_id"] == metric else a
            for a in pilot.plan["metrics"]
        ]}
        with pytest.raises(ValueError, match=f"missing metric approval for {metric}"):
            snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)
        db.rollback()
    check("center")
    check("outside", ("0.65","-1.45","3.75"))
    check("width", width="0.35")
    plan(5.65)
    check("boundary")
    plan(5.627875082683257)
    check("straddle")
    plan(5.6278750827)
    check("narrow")
    plan(8)
    check("subdivide", width="1.25")
    check("slack", ("3.25","2.15","3.750072"),"0")
    check("edge", ("3.18","2.08","3.75"),"0.05")
    plan(5.51)
    check("tight")
    plan(5.49)
    check("low",width="0")
    plan(4.9,"lower")
    check("lower")
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write("PUT","/design-units",{"units":[
        {"id":u["id"],"replicate_kind":"grouped","replicate_group":"common"}
        for u in units if u["position"] in (14,15)]})
    check("grouped")
    held = next(u for u in units if u["position"] == 13)
    study.write("PUT","/design-units",{"units":[{"id":held["id"],"design_role":"validation"}]})
    check("validation")
    study.write("PUT","/design-units",{"units":[{"id":held["id"],"design_role":"center_point",
        "replicate_kind":"grouped","replicate_group":"common"}]})
    check("three",width="0")
