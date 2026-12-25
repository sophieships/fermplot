"""Run in the isolated API test checkout, with only seeded experiment data."""

import json
import os
import subprocess
from hashlib import sha256
from itertools import product
from pathlib import Path
from time import perf_counter
from uuid import UUID

import pytest
from app.db.database import engine as application_engine
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    ActivePilotCataloguePlan,
    AnalysisResult,
    MeasurementType,
    PilotCatalogueRegistration,
    Run,
    ScientificInputManifest,
)
from psycopg import sql
from sqlalchemy import event, select
from sqlalchemy import text as query
from sqlalchemy.orm import Session
from tests import analysis_plan_fixtures, retained_execution_fixtures
from tests.response_fixtures import _versions
from tests.source import snapshot
from tests.test_study_effects_equipment_api import _body, _effects, _post, _setting
from tests.test_study_effects_reference import _fixture

study = analysis_plan_fixtures.study
scalar_fixture = retained_execution_fixtures.scalar_fixture


def _source(study):
    engine = study.engine.execution_options(isolation_level="REPEATABLE READ")
    with Session(engine) as db:
        return snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)


def _capture(study, name, center, width):
    engine = study.engine.execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)
    imported = []

    def share(connection):
        options = connection.get_execution_options()
        if options.get("postgresql_readonly"):
            assert options["isolation_level"] == "REPEATABLE READ"
            # PostgreSQL requires the snapshot before the route's first SELECT.
            with connection.connection.cursor() as cursor:
                cursor.execute(sql.SQL("SET TRANSACTION SNAPSHOT {}").format(sql.Literal(token)))
                cursor.execute("SELECT pg_current_snapshot()::text, "
                               "pg_visible_in_snapshot(%s::xid8, pg_current_snapshot())", (marker,))
                seen, visible = cursor.fetchone()
                assert not visible
                imported.append(seen)

    with Session(engine) as db:
        token, revision = db.execute(query("SELECT pg_export_snapshot(), pg_current_snapshot()::text")).one()
        source = snapshot(db, DEVELOPMENT_SANDBOX_ID, study.experiment_id)
        # A later committed transaction must be invisible in both imported snapshots.
        with study.engine.begin() as other:
            marker = other.scalar(query("SELECT pg_current_xact_id()::text"))
        with study.engine.connect() as fresh:
            assert fresh.scalar(query("SELECT pg_visible_in_snapshot(CAST(:x AS xid8), "
                                      "pg_current_snapshot())"), {"x":marker})
        event.listen(application_engine, "begin", share)
        try:
            info = _effects(study)
            assert imported == [revision]
            setting = _setting(info, **{k:(v,width) for k,v in zip("ABC",center,strict=True)})
            req = _body(info, setting=setting)
            start = perf_counter()
            answer = study.client.post(study.root + "/effects/equipment", json=req)
            assert answer.status_code == 200, answer.text
            assert answer.headers["Cache-Control"] == "private, no-store"
            sent = json.loads(answer.request.content)
            assert sent == req
            result = answer.json()
            elapsed = perf_counter() - start
            assert imported == [revision, revision]
        finally:
            event.remove(application_engine, "begin", share)
    estimate = result["result"]["center"]["estimate"]
    unit = info["responses"][0]["output_unit"]
    script = (
        'import {formatMeasurement as fmt} from "../frontend/src/lib/format-measurement.ts";'
        f"console.log(fmt({json.dumps(estimate)}, {json.dumps(unit['symbol'])}))"
    )
    text = subprocess.check_output(["bun","-e",script], text=True).strip()
    sent_hash = sha256(json.dumps(sent, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    record = {"schema":"equipment-v3", "sent_digest":sent_hash, "snapshot":revision, "source":source, "effects":info,
              "request":req, "result":result, "display":text, "seconds":elapsed}
    encoded = json.dumps(record, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",",":")).encode()
    base = Path(os.environ["FERM_OUT"]) / name
    base.with_suffix(".json").write_bytes(encoded)
    base.with_suffix(".sha256").write_text(sha256(encoded).hexdigest())
    return req


@pytest.mark.integration
@pytest.mark.parametrize("study", [("box-behnken","minimize")], indirect=True)
def test_capture(study):
    target = _versions(study.client,study.experiment_id)["Peak"]["id"]
    def plan(value, side="upper"):
        doc = {"schema_version":1,"effects_model":"full_quadratic",
               "response_limits":[{"response_id":target,side:value}]}
        study.write("PUT","/analysis-plan",{"document":doc})

    center = ("1.95","0.35","3.75")
    def check(name,point=center,width="0.1"):
        return _capture(study, name, point, width)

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
    original = check("center")
    check("outside", ("0.65","-1.45","3.75"))
    check("width", width="0.35")
    plan(5.65)
    assert _post(study, original, expected=409)["detail"]["code"] == "effects_equipment_stale"
    check("boundary")
    plan(5.627875082683257)
    check("straddle")
    plan(5.6278750826835)
    check("close")
    plan(5.6278750827)
    check("narrow")
    plan(6.55)
    check("curved", ("2.6","1.55","4.95"), "0.3")
    plan(6.53)
    check("curved-low", ("2.6","1.55","4.95"), "0.3")
    plan(-0.0,"lower")
    check("zero-limit")
    plan(1e16)
    check("large-limit")
    plan(8)
    check("subdivide", width="1.25")
    check("maximum", ("3.25","2.15","3.75"),"0")
    check("slack", ("3.25","2.15","3.750072"),"0")
    check("edge", ("3.18","2.08","3.75"),"0.05")
    plan(5.51)
    check("tight")
    plan(5.49)
    check("low",width="0")
    plan(4.9,"lower")
    check("lower")
    units = study.client.get(study.root + "/design-units").json()["units"]
    for role in ("validation", "center_point"):
        study.write("PUT","/design-units",{"units":[
            {"id":u["id"],"design_role":role} for u in units if u["position"] in (14,15)]})
        if role == "validation":
            check("independent")
            check("shift", ("1.951","0.35","3.75"))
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
    with Session(study.engine) as db:
        analysis_plan_fixtures.set_retained_peak(db, study.run_ids[12], 5.323)
        db.get_one(Run, study.run_ids[12]).data_revision += 1
        db.commit()
    study.refresh([study.run_ids[12]])
    check("rounded-sum", width="0")


def _design(name):
    signs = (-1,1)
    if name == "axial":
        corners = list(product(signs, repeat=3))
        axes = [tuple(1.68 * sign if i == j else 0 for i in range(3))
                for j in range(3) for sign in signs]
        return corners + axes + [(0, 0, 0)]
    if name == "corners":
        inner = [(a/2, 7*b/8, 3*c/4) for a,b,c in product(signs, repeat=3)]
        outer = [(a,b,0) for a,b in product(signs,repeat=2)]
        return inner + outer + [(0,0,1),(0,0,-1),(0,0,0)]
    edges = [p for p in product((-1,0,1),repeat=3) if p.count(0) == 1]
    if name == "skew":
        edges = [(a, 0.75*b if a == b else b, c) for a,b,c in edges]
    if name == "thirds":
        edges = [(a if b else 3*a,b,c) for a,b,c in edges]
        return edges + [(3,0,0),(-3,0,0),(0,0,0)]
    return edges + [(1,0,0),(-1,0,0),(0,0,0)]


@pytest.mark.integration
@pytest.mark.parametrize("study", [("box-behnken","maximize")], indirect=True)
@pytest.mark.parametrize("name", ["edges", "thirds", "corners", "skew", "axial"])
def test_design(study, name):
    points = _design(name)
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write("PUT","/design-units",{"units":[
        {"id":u["id"],"design_role":"factorial"} for u in units if u["position"] in (13,14)]})
    _assign(study, points)
    response = _versions(study.client,study.experiment_id)["Peak"]["id"]
    doc = {"schema_version":1,"effects_model":"full_quadratic",
           "response_limits":[{"response_id":response,"upper":10}]}
    study.write("PUT","/analysis-plan",{"document":doc})
    analysis_plan_fixtures.refresh_effects_values(
        study, [5 + (i+a*b+2*a*c-b*c)/8 for i,(a,b,c) in enumerate(points)])
    _capture(study, name, ("0","0","0"), "0.1")
    if name == "skew":
        return
    if name == "thirds":
        _capture(study, "double-round", ("1.00000000000000002775557561562791351059","0","0"), "0")
    _capture(study, name+"-shift", ("0.001","0.002","-0.003"), "0.1")
    _capture(study, name+"-offset", ("0.15","0.1","0.05"), "0.01")
    _capture(study, name+"-wide", ("0","0","0"), "1.05")

def _assign(study, points):
    units = study.client.get(study.root + "/design-units").json()["units"]
    factors = study.client.get(study.root + "/factors").json()["factors"]
    assert len(units) == len(points)
    study.write("PUT","/conditions",{"assignments":[
        {"unit_id":u["id"],"factor_id":f["id"],"kind":"planned","value_numeric":str(level)}
        for u in units for f,level in zip(factors,points[u["position"]-1],strict=True)]})


@pytest.mark.integration
@pytest.mark.parametrize("study", [("box-behnken","maximize")], indirect=True)
def test_face_centered(study, scalar_fixture):
    rows = _fixture("D3")["inputs"]["units"]
    with Session(study.engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        added = []
        for i in range(len(study.run_ids)+1,len(rows)+1):
            run = retained_execution_fixtures.retained_run(
                db, metric, name=f"Center {i}", experiment_id=study.experiment_id)
            retained_execution_fixtures.attach_retained_source(db, run, scalar_fixture.root, quota=False)
            added.append({"run_id":str(run.id),"unit":{"position":i,"sample_role":"treatment",
                          "design_role":"center_point","replicate_kind":"independent"}})
            study.run_ids.append(run.id)
        db.commit()
    study.write("POST","/runs",{"bindings":added})
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write("PUT","/design-units",{"units":[
        {"id":u["id"],"design_role":"factorial"} for u in units if u["position"] in (13,14)]})
    _assign(study, [row["levels"] for row in rows])
    response = _versions(study.client,study.experiment_id)["Peak"]["id"]
    study.write("PUT","/analysis-plan",{"document":{"schema_version":1,"effects_model":"full_quadratic",
                "response_limits":[{"response_id":response,"upper":5.0}]}})
    analysis_plan_fixtures.refresh_effects_reference(study,"D3")
    for name,width in [("cube","0.1"),("cube-wide","1.4")]:
        _capture(study, name, ("1.95","0.35","3.75"), width)

    for name,limit,center,width in [
        ("saddle",3.76,("2.34","-0.01","4.11"),"0.25"),
        ("saddle-wide",3.95,("1.95","0.35","3.75"),"0.75"),
        ("saddle-low",3.75,("2.34","-0.01","4.11"),"0.25"),
    ]:
        study.write("PUT","/analysis-plan",{"document":{"schema_version":1,"effects_model":"full_quadratic",
                    "response_limits":[{"response_id":response,"upper":limit}]}})
        _capture(study, name, center, width)
