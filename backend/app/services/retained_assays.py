"""Stream retained assay inputs and resolve same-sample titer partners."""

import math
from collections.abc import Iterator
from typing import cast as type_cast
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Row, Select, String, Subquery, and_, case, cast, func, literal, null, select
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.orm import Session

from app.core.quantity_kinds import PAIRED_TITER_PARTNER_UNITS, TITER_MASS_CONCENTRATION_UNIT
from app.models.domain import Acquisition, AssayResult, IngestionJob, MeasurementType, Run, Sample
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval
from app.schemas.retained_inputs import RetainedObservation
from app.schemas.retained_numbers import RetainedNumber
from app.schemas.scientific_specs import ScientificSpecV1, SpecInput, TiterPartner
from app.services.retained_reservation import text_bytes
from app.services.retained_snapshot import (
    MAX_RECORD_BYTES,
    ORIGIN_ADAPTER,
    InputView,
    RecordContext,
    RetainedInputView,
    bounded_json,
    eligibility,
    titer_unit,
)
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_eligibility import assay_ineligibility_reason
from app.services.unit_conversion import normalize_value, units_share_dimension


def assay_query(
    workspace_id: UUID, run_id: UUID, given: SpecInput, unit_fingerprints: dict[str, str]
) -> Subquery:
    """Select every assay result of the metric independently of quality and numeric availability."""
    model = AssayResult
    evidence = model.result_metadata["scientific_unit_evidence"]
    review = model.result_metadata["scientific_unit_review"]
    source = model.data_source_id
    gap = (
        select(IngestionJob.id)
        .join(MeasurementType, MeasurementType.id == given.metric_id)
        .where(
            IngestionJob.id == model.ingestion_job_id,
            IngestionJob.step_details["assay_ingest"]["omitted_metrics"].op("?")(
                MeasurementType.code
            ),
        )
        .exists()
    )
    canonical = func.coalesce(
        model.canonical_unit_id,
        cast(evidence["canonical_unit_id"].astext, model.canonical_unit_id.type),
        cast(review["declared_canonical_unit_id"].astext, model.canonical_unit_id.type),
    )
    join = (
        model.__table__.join(Sample, Sample.id == model.sample_id)
        .join(Run, Run.id == model.run_id)
        .outerjoin(Acquisition, Acquisition.id == model.acquisition_id)
    )
    projection = and_(
        Acquisition.source_kind == "timeseries",
        model.observation_origin["kind"].astext == "source_cell",
    )
    nonnumeric = case(
        (model.value_text.is_not(None), "text"),
        (model.value_json.is_not(None), "json"),
        else_=null(),
    )
    scope = [Run.workspace_id == workspace_id, model.run_id == run_id]
    if given.assay_method is not None:
        scope.append(model.method == given.assay_method)
    proof = func.jsonb_build_object(
        "origin",
        model.observation_origin,
        "evidence",
        evidence,
        "review",
        review,
        "value_text",
        model.value_text,
    )
    bounded, size = bounded_json(proof)
    origin = model.observation_origin
    source_origin = and_(
        source.is_not(None),
        origin
        == func.jsonb_strip_nulls(
            func.jsonb_build_object(
                "kind",
                "assay_result",
                "data_source_id",
                cast(source, String),
                "sample_id",
                cast(model.sample_id, String),
                "measurement_type_id",
                cast(model.measurement_type_id, String),
                "aliquot",
                model.aliquot,
                "injection",
                model.injection,
                "repeat_ordinal",
                model.repeat_ordinal,
            )
        ),
    )
    manual_origin = and_(
        origin["kind"].astext == "manual_entry",
        source.is_(None),
        origin["entry_id"].astext.op("~")(
            "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
        ),
        origin.op("-")(array(["kind", "entry_id"])) == cast(literal("{}"), JSONB),
    )
    return (
        select(
            model.id.label("assay_result_id"),
            model.acquisition_id.label("acquisition_id"),
            source.label("data_source_id"),
            model.unit_id.label("source_unit_id"),
            canonical.label("canonical_unit_id"),
            model.canonical_value_numeric.label("value"),
            Sample.sample_time_hours.label("native_time"),
            Sample.sample_ts_utc.label("timestamp"),
            model.quality.label("quality"),
            model.measurement_type_version.label("metric_version"),
            model.value_numeric.label("reported_value"),
            model.censoring.label("censoring"),
            model.canonical_value_numeric.label("normalized_value"),
            model.sample_id.label("sample_id"),
            Sample.sample_code.label("sample_code"),
            model.method.label("assay_method"),
            model.ingestion_job_id.label("job_id"),
            evidence["unit_resolution"].astext.label("unit_resolution"),
            nonnumeric.label("nonnumeric_kind"),
            gap.label("import_gap"),
            assay_ineligibility_reason(model, unit_fingerprints=unit_fingerprints).label(
                "unit_reason"
            ),
            projection.label("projection"),
            (source_origin | manual_origin).label("origin_valid"),
            func.coalesce(origin, cast(literal("{}"), JSONB)).label("origin_order"),
            bounded.label("proof"),
            size.label("proof_size"),
        )
        .select_from(join)
        .where(*scope, model.measurement_type_id == given.metric_id)
        .subquery()
    )


def titer_partner_approval(
    db: Session,
    spec: ScientificSpecV1,
    plan: PilotCataloguePlan,
) -> tuple[MeasurementType, PilotMetricApproval] | None:
    """Resolve the reviewed dry cell weight or broth density metric needed by a basis."""
    code = spec.input.partner_code
    if code is None:
        return None
    metric = db.scalar(select(MeasurementType).where(MeasurementType.code == code))
    if metric is None or (
        (
            code == "dry_cell_weight"
            and (metric.quantity_kind, metric.species) != ("concentration", "biomass")
        )
        or (code == "broth_density" and metric.quantity_kind != "density")
    ):
        return None
    approval = next(
        (approval for approval in plan.metrics if approval.metric_id == metric.id), None
    )
    return (metric, approval) if approval else None


class AssayInputs:
    """The assay results of one run's metric, selected and excluded in SQL."""

    def __init__(
        self,
        db: Session,
        workspace_id: UUID,
        run_id: UUID,
        spec: InputView,
        unit_fingerprints: dict[str, str],
        partner: tuple[MeasurementType, PilotMetricApproval] | None = None,
    ) -> None:
        self._db = db
        self._base = assay_query(workspace_id, run_id, spec.input, unit_fingerprints)
        self._balance = isinstance(spec, RetainedInputView)
        self._reason = null()
        self._partner_symbol = None
        if isinstance(spec, ScientificSpecV1) and spec.input.density_kg_per_l is None:
            self._partner_symbol = PAIRED_TITER_PARTNER_UNITS.get(spec.input.titer_basis)
        self._partner = None
        if self._partner_symbol is not None and partner is not None:
            metric, approval = partner
            partner_input = spec.input.model_copy(
                update={"metric_id": metric.id, "assay_method": None}
            )
            self._partner = (
                assay_query(
                    workspace_id,
                    run_id,
                    partner_input,
                    unit_fingerprints,
                ),
                approval,
            )
        self._unavailable: set[UUID] = set()

    def source_ids(self, limit: int) -> list[UUID]:
        """Return the data sources the results come from, in order, at most ``limit``."""
        return type_cast(
            list[UUID],
            list(
                self._db.scalars(
                    self._identities("data_source_id").order_by("data_source_id").limit(limit)
                )
            ),
        )

    def acquisition_ids(self) -> Select[UUID | None]:
        """Select the acquisitions the results belong to."""
        return self._identities("acquisition_id")

    def _identities(self, key: str) -> Select[UUID | None]:
        column = self._base.c[key]
        selected = select(column).where(column.is_not(None))
        if self._partner is None:
            return selected.distinct()
        partner = self._partner[0].c
        return select(
            selected.union(
                select(partner[key]).where(
                    partner[key].is_not(None),
                    partner.sample_id.in_(select(self._base.c.sample_id)),
                )
            )
            .subquery()
            .c[key]
        )

    def mapping_ids(self) -> tuple[UUID, ...]:
        """Name no metric mapping: an assay result is not normalized by one."""
        return ()

    def exceeds(self, limit: int) -> bool:
        """Whether there are more than ``limit`` results, counted before any is read."""
        bounded = select(self._base.c.assay_result_id).limit(limit + 1).subquery()
        return self._db.execute(select(func.count()).select_from(bounded)).scalar_one() > limit

    def retained_size(self) -> tuple[int, int]:
        """Return the result count and the database bytes of what varies between their records."""
        base = self._base
        varying = (
            base.c.proof_size + text_bytes(base.c.assay_method) + text_bytes(base.c.unit_resolution)
        )
        if self._partner_symbol is not None or self._balance:
            varying += text_bytes(base.c.sample_code) + 48
        results, size = self._db.execute(
            select(func.count(), func.coalesce(func.sum(varying), 0)).select_from(base)
        ).one()
        return int(results), int(size)

    def exclude(
        self,
        approval: PilotMetricApproval,
        unavailable: set[UUID],
        log_incompatible: tuple[UUID, ...] = (),
    ) -> None:
        """Choose each result's primary resolver exclusion."""
        self._unavailable = unavailable
        self._reason = eligibility(
            self._base, approval, unavailable, log_incompatible=log_incompatible
        )

    def eligible_acquisitions(self) -> tuple[int, UUID | None]:
        """Count the acquisitions holding an admitted result, and name the only one."""
        candidates = (
            select(self._base.c.acquisition_id)
            .where(self._reason.is_(None) | self._base.c.import_gap)
            .distinct()
            .subquery()
        )
        count = self._db.execute(select(func.count()).select_from(candidates)).scalar_one()
        sole = self._db.scalar(select(candidates.c.acquisition_id)) if count == 1 else None
        return count, sole

    def _partner_statement(
        self, statement: Select[*tuple[object, ...]], context: RecordContext
    ) -> Select[*tuple[object, ...]]:
        if self._partner is None or self._partner_symbol is None:
            return statement
        partner, approval = self._partner
        reference = titer_unit(context.units, self._partner_symbol)
        source = context.units[approval.canonical_unit_id]
        if reference is None or (
            (source.symbol, reference.symbol) != ("g/L", "kg/L")
            and not units_share_dimension(source, reference)
        ):
            return statement
        fields = partner.c
        candidates = (
            select(fields.assay_result_id, fields.value)
            .where(
                fields.sample_id == self._base.c.sample_id,
                eligibility(partner, approval, self._unavailable).is_(None),
                fields.censoring.is_(None),
                fields.quality.in_(context.spec.selection.quality),
                fields.value >= 0
                if self._partner_symbol == TITER_MASS_CONCENTRATION_UNIT
                else fields.value > 0,
                fields.value < math.inf,
            )
            .correlate(self._base)
            .limit(2)
            .subquery()
        )
        evidence = select(
            func.array_agg(candidates.c.assay_result_id).label("partner_ids"),
            func.array_agg(candidates.c.value).label("partner_values"),
        ).lateral()
        return statement.join(evidence, literal(True)).add_columns(*evidence.c)

    def _partner_evidence(
        self, row: Row[*tuple[object, ...]], context: RecordContext
    ) -> TiterPartner | None:
        if self._partner_symbol is None:
            return None
        facts = TiterPartner(sample_id=row.sample_id, sample_code=row.sample_code)
        ids = getattr(row, "partner_ids", None) or []
        if len(ids) > 1:
            return facts.model_copy(update={"ambiguous": True})
        if not ids or self._partner is None:
            return facts
        source = context.units[self._partner[1].canonical_unit_id]
        try:
            measured = row.partner_values[0]
            if (source.symbol, self._partner_symbol) == ("g/L", "kg/L"):
                value = measured / 1000
            else:
                value = normalize_value(
                    measured, source, titer_unit(context.units, self._partner_symbol)
                )
        except OverflowError:
            return facts
        return TiterPartner(
            sample_id=row.sample_id,
            sample_code=row.sample_code,
            assay_result_id=ids[0],
            value=value,
        )

    def records(self, context: RecordContext) -> Iterator[RetainedObservation]:
        """Stream complete records in origin order with a bounded driver buffer."""
        base = self._base
        statement = (
            select(
                *(column for column in base.c if column.key != "origin_order"),
                self._reason.label("exclusion"),
            )
            .order_by(base.c.origin_order, base.c.assay_result_id)
            .execution_options(yield_per=1, stream_results=True)
        )
        with self._db.execute(self._partner_statement(statement, context)) as cursor:
            for row in cursor:
                context.checkpoint()
                if row.proof_size > MAX_RECORD_BYTES:
                    raise RetainedStorageError("retained_record_limit")
                proof = row.proof
                origin = None
                if proof["origin"] is not None:
                    try:
                        origin = ORIGIN_ADAPTER.validate_python(proof["origin"])
                    except ValidationError:
                        # origin_valid and ORIGIN_ADAPTER encode the same rule in SQL and in
                        # Python; disagreement means they have drifted and the snapshot is
                        # untrustworthy. A row origin_valid already rejected has an exclusion.
                        if row.origin_valid:
                            raise
                yield context.record(
                    exclusion=row.exclusion,
                    origin=origin,
                    value=row.value,
                    native=row.native_time,
                    timestamp=row.timestamp,
                    censoring=row.censoring,
                    sample_code=row.sample_code if self._balance else None,
                    titer_partner=self._partner_evidence(row, context),
                    assay_result_id=row.assay_result_id,
                    acquisition_id=row.acquisition_id,
                    reported_value=RetainedNumber.encode(row.reported_value),
                    normalized_value=RetainedNumber.encode(row.normalized_value),
                    quality=row.quality,
                    nonnumeric_kind=row.nonnumeric_kind,
                    value_text=proof["value_text"],
                    metric_mapping_id=None,
                    sample_id=row.sample_id,
                    assay_method=row.assay_method,
                    ingestion_job_id=row.job_id,
                    data_source_id=row.data_source_id,
                    metric_version=row.metric_version,
                    source_unit_id=row.source_unit_id,
                    canonical_unit_id=row.canonical_unit_id,
                    unit_resolution=row.unit_resolution,
                    unit_evidence=proof["evidence"],
                    unit_review=proof["review"],
                )
