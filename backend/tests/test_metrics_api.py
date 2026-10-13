"""Tests for metrics API endpoints."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.models.domain import MeasurementType, MetricRevision
from app.schemas.metrics import MetricCreate, MetricUpdate, QualityRuleConfigList
from tests.db_doubles import FakeQuery
from tests.identity_doubles import FakeQuery as FilteringQuery, matches_criterion


TEST_ACTOR = "test_actor"


class TestMetricSchemas:
    """Unit tests for Pydantic schema validators."""

    @pytest.mark.parametrize("molar_mass", [-1.0, 0.0], ids=["negative", "zero"])
    def test_molar_mass_must_be_positive(self, molar_mass):
        with pytest.raises(ValueError, match="molar_mass must be positive"):
            MetricCreate(display_name="Test Metric", molar_mass=molar_mass)

    @pytest.mark.parametrize("molar_mass", [180.16, None], ids=["positive", "absent"])
    def test_molar_mass_positive_or_absent_allowed(self, molar_mass):
        metric = MetricCreate(display_name="Test Metric", molar_mass=molar_mass)
        assert metric.molar_mass == molar_mass

    @pytest.mark.parametrize(
        ("validation_min", "validation_max"),
        [(0.0, 100.0), (50.0, 50.0), (0.0, None), (None, 100.0)],
        ids=["min_below_max", "min_equals_max", "min_only", "max_only"],
    )
    def test_validation_range_accepted(self, validation_min, validation_max):
        metric = MetricCreate(
            display_name="Test Metric",
            validation_min=validation_min,
            validation_max=validation_max,
        )
        assert metric.validation_min == validation_min
        assert metric.validation_max == validation_max

    def test_validation_range_min_greater_than_max_rejected(self):
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricCreate(display_name="Test Metric", validation_min=100.0, validation_max=0.0)

    def test_quality_rule_schema_rejects_unknown_rules(self):
        with pytest.raises(ValueError, match="Unknown quality rule"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "mystery", "params": {}, "severity": "warn"},
                ]
            )

    def test_quality_rule_schema_rejects_invalid_params(self):
        with pytest.raises(ValueError, match="impossible rule requires hard_min"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "impossible", "params": {}, "severity": "warn"},
                ]
            )


class TestMetricUpdateSchema:
    """Unit tests for MetricUpdate validators."""

    def test_update_molar_mass_must_be_positive(self):
        with pytest.raises(ValueError, match="molar_mass must be positive"):
            MetricUpdate(molar_mass=-1.0)

    def test_update_validation_range_rejected(self):
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricUpdate(validation_min=100.0, validation_max=0.0)


class TestGenerateCode:
    """Unit tests for code generation from display_name."""

    @pytest.mark.parametrize(
        ("display_name", "expected_code"),
        [
            ("Online pH", "online_ph"),
            ("Temperature", "temperature"),
            ("Viable Cell Density", "viable_cell_density"),
            ("DO (%)", "do"),
            ("Biomass  (g/L)", "biomass_g_l"),
            ("  Leading and Trailing  ", "leading_and_trailing"),
            ("Turbidité μg/mL", "turbidit_g_ml"),
            ("___Already__Slugged___", "already_slugged"),
        ],
    )
    def test_generate_code_normalizes_edge_cases(self, display_name, expected_code):
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code(display_name) == expected_code

    @pytest.mark.parametrize("display_name", ["", "   ", "-"])
    def test_generate_code_raises_on_empty_slug(self, display_name):
        from app.api.endpoints.metrics import _generate_code

        with pytest.raises(ValueError, match="empty slug"):
            _generate_code(display_name)


class TestMetricsEndpointsWithMocks:
    """Tests for metrics endpoints using mocked database."""

    @pytest.fixture(autouse=True)
    def _disable_audit_strict(self, monkeypatch, http_request):
        """Mock DB tests don't resolve FastAPI Depends; disable strict audit."""
        monkeypatch.setenv("AUDIT_STRICT", "false")
        self.request = http_request

    def _create_mock_metric(self, code: str = "test_metric", name: str = "Test Metric", **kwargs):
        """Create a mock MeasurementType."""
        metric = MagicMock(spec=MeasurementType)
        metric.id = kwargs.get("id", uuid4())
        metric.code = code
        metric.name = name
        metric.description = kwargs.get("description")
        metric.measurement_category = kwargs.get("measurement_category")
        metric.default_unit_id = kwargs.get("default_unit_id")
        metric.data_type = kwargs.get("data_type", "numeric")
        metric.molar_mass = kwargs.get("molar_mass")
        metric.method = kwargs.get("method")
        metric.basis = kwargs.get("basis")
        metric.wavelength = kwargs.get("wavelength")
        metric.assay_type = kwargs.get("assay_type")
        metric.is_timeseries = kwargs.get("is_timeseries", True)
        metric.alternative_names = kwargs.get("alternative_names", [])
        metric.valid_range_min = kwargs.get("valid_range_min")
        metric.valid_range_max = kwargs.get("valid_range_max")
        metric.analysis_role = kwargs.get("analysis_role")
        metric.current_version = kwargs.get("current_version", 1)
        metric.is_active = kwargs.get("is_active", True)
        metric.is_reviewed = kwargs.get("is_reviewed", True)
        metric.created_at = kwargs.get("created_at", datetime.now(timezone.utc))
        metric.updated_at = kwargs.get("updated_at", datetime.now(timezone.utc))
        return metric

    @pytest.mark.parametrize(
        "options,expected_codes",
        [
            ({}, ["reviewed", "unreviewed"]),
            ({"include_unreviewed": False}, ["reviewed"]),
            ({"include_inactive": True}, ["reviewed", "unreviewed", "inactive"]),
        ],
    )
    def test_list_metrics_filters_and_pages(
        self, options, expected_codes, api_client, principal_factory, monkeypatch
    ):
        query = FakeQuery(
            [
                self._create_mock_metric(code="reviewed"),
                self._create_mock_metric(code="unreviewed", is_reviewed=False),
                self._create_mock_metric(code="inactive", is_active=False),
            ]
        )

        def filter_rows(*criteria):
            query.items = [
                row for row in query.items if all(matches_criterion(row, c) for c in criteria)
            ]
            return query

        monkeypatch.setattr(query, "filter", filter_rows)
        db = MagicMock()
        db.query.return_value = query
        client = api_client(db=db, principal=principal_factory())
        offset = 1 if len(expected_codes) > 1 else 0
        response = client.get("/api/metrics", params={**options, "limit": 1, "offset": offset})

        assert response.status_code == 200, response.text
        assert response.json()["total"] == len(expected_codes)
        assert [item["code"] for item in response.json()["metrics"]] == expected_codes[
            offset : offset + 1
        ]

    def test_metric_responses_serialize_display_name(self, api_client, principal_factory):

        metric = self._create_mock_metric(
            code="glucose_conc",
            name="Glucose Concentration",
            valid_range_min=0.0,
            valid_range_max=100.0,
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        )
        list_query = MagicMock()
        list_query.count.return_value = 1
        list_query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [
            metric
        ]
        detail_query = MagicMock()
        detail_query.filter.return_value.first.return_value = metric
        mock_db = MagicMock()
        mock_db.query.side_effect = [list_query, detail_query]

        client = api_client(
            db=mock_db,
            principal=principal_factory(display_name="Test User", principal_type="user", roles=[]),
        )
        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            list_response = client.get(
                "/api/metrics",
                params={"include_inactive": True, "include_unreviewed": True},
            )
            detail_response = client.get("/api/metrics/glucose_conc")

        assert list_response.status_code == 200
        list_item = list_response.json()["metrics"][0]
        assert list_item["display_name"] == "Glucose Concentration"
        assert "name" not in list_item

        assert detail_response.status_code == 200
        detail_body = detail_response.json()
        assert detail_body["display_name"] == "Glucose Concentration"
        assert detail_body["validation_min"] == 0.0
        assert detail_body["validation_max"] == 100.0
        assert detail_body["version"] == 1
        assert {
            key: detail_body[key] for key in ("method", "basis", "wavelength", "assay_type")
        } == {
            "method": "HPLC",
            "basis": "dry_weight",
            "wavelength": 600.0,
            "assay_type": "offline",
        }
        assert "name" not in detail_body
        assert "valid_range_min" not in detail_body
        assert "current_version" not in detail_body

    def test_get_metric_not_found_returns_404(self):
        from app.api.endpoints.metrics import get_metric
        from fastapi import HTTPException

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        with pytest.raises(HTTPException) as exc_info:
            get_metric(
                request=self.request(),
                code="nonexistent",
                db=mock_db,
            )

        assert exc_info.value.status_code == 404

    @pytest.mark.parametrize(
        "qualifiers,expected_code",
        [
            ({}, "glucose"),
            ({"method": "HPLC"}, "glucose_method_hplc"),
            ({"method": "enzymatic"}, "glucose_method_enzymatic"),
            (
                {
                    "method": "HPLC",
                    "basis": "dry_weight",
                    "wavelength": 600.0,
                    "assay_type": "offline",
                },
                "glucose_method_hplc_basis_dry_weight_wavelength_600_assay_type_offline",
            ),
        ],
    )
    def test_create_metric_preserves_identity_and_qualifiers(self, qualifiers, expected_code):
        from app.api.endpoints.metrics import create_metric

        db = MagicMock()
        db.query.return_value = FakeQuery()

        def assign_identity(obj):
            obj.id = uuid4()
            obj.created_at = obj.updated_at = datetime.now(timezone.utc)

        db.add.side_effect = assign_identity
        result = create_metric(
            request=self.request(),
            metric_data=MetricCreate(display_name="Glucose", **qualifiers),
            actor=TEST_ACTOR,
            db=db,
        )

        metric = next(
            call.args[0]
            for call in db.add.call_args_list
            if isinstance(call.args[0], MeasurementType)
        )
        assert metric.code == result.code == expected_code
        assert {key: getattr(metric, key) for key in qualifiers} == qualifiers
        assert {key: getattr(result, key) for key in qualifiers} == qualifiers
        db.commit.assert_called_once()

    def test_create_metric_duplicate_returns_409(self):
        from app.api.endpoints.metrics import create_metric
        from fastapi import HTTPException

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = self._create_mock_metric()
        mock_db.query.return_value = mock_query

        metric_data = MetricCreate(display_name="Test Metric")

        with pytest.raises(HTTPException) as exc_info:
            create_metric(
                request=self.request(),
                metric_data=metric_data,
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert exc_info.value.status_code == 409

    def test_delete_metric_soft_deletes(self):
        from app.api.endpoints.metrics import delete_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(is_active=True)
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        delete_metric(
            request=self.request(method="DELETE"),
            code="test_metric",
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.is_active is False
        mock_db.commit.assert_called_once()

    def test_review_metric_sets_flag(self):
        from app.api.endpoints.metrics import review_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(is_reviewed=False)
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        review_metric(
            request=self.request(),
            code="test_metric",
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.is_reviewed is True
        mock_db.commit.assert_called_once()

    def test_update_metric_creates_pre_change_revision_snapshot(self):
        from app.api.endpoints.metrics import update_metric
        from app.schemas.auth import Principal

        metric = MeasurementType(
            id=uuid4(),
            code="glucose",
            name="Glucose",
            description="Original description",
            default_unit_id=uuid4(),
            data_type="numeric",
            valid_range_min=0.0,
            valid_range_max=10.0,
            molar_mass=180.16,
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
            metadata_schema={"type": "object"},
            is_timeseries=True,
            alternative_names=["Dextrose"],
            measurement_category="offline_assay",
            is_active=True,
            is_reviewed=True,
            analysis_role="substrate",
            current_version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        actor = Principal(
            id=uuid4(),
            display_name="Dr. Ada Scientist",
            principal_type="user",
            roles=["admin"],
        )
        mock_db = MagicMock()
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric
        mock_db.query.return_value = metric_query
        added_objects: list[object] = []

        def capture_add(obj):
            added_objects.append(obj)

        mock_db.add.side_effect = capture_add
        default_unit_id = uuid4()

        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            response = update_metric(
                request=self.request(method="PUT"),
                code="glucose",
                metric_data=MetricUpdate(
                    display_name="Glucose Feed",
                    description="Updated description",
                    method="LC-MS",
                    default_unit_id=default_unit_id,
                    molar_mass=180.2,
                    basis="wet_weight",
                    wavelength=700.0,
                    assay_type="online",
                    is_timeseries=False,
                    alternative_names=["Glucose Feed"],
                    validation_min=1.0,
                    validation_max=20.0,
                ),
                actor=actor,
                db=mock_db,
            )

        revision = next(obj for obj in added_objects if isinstance(obj, MetricRevision))
        assert revision.version == 1
        assert revision.changed_by == "Dr. Ada Scientist"
        assert revision.snapshot["name"] == "Glucose"
        assert revision.snapshot["description"] == "Original description"
        assert revision.snapshot["analysis_role"] == "substrate"
        assert revision.snapshot["method"] == "HPLC"
        assert revision.snapshot["basis"] == "dry_weight"
        assert revision.snapshot["wavelength"] == 600.0
        assert revision.snapshot["assay_type"] == "offline"
        assert revision.snapshot["metadata_schema"] == {"type": "object"}
        assert metric.current_version == 2
        assert metric.name == "Glucose Feed"
        assert metric.description == "Updated description"
        assert metric.method == "LC-MS"
        assert response.version == 2
        assert metric.default_unit_id == default_unit_id
        assert metric.molar_mass == 180.2
        assert metric.basis == "wet_weight"
        assert metric.wavelength == 700.0
        assert metric.assay_type == "online"
        assert metric.is_timeseries is False
        assert metric.alternative_names == ["Glucose Feed"]
        assert metric.valid_range_min == 1.0
        assert metric.valid_range_max == 20.0

    def test_quality_rule_endpoints_round_trip_config(self):
        from app.api.endpoints.metrics import (
            get_metric_quality_rules,
            update_metric_quality_rules,
        )
        from app.schemas.auth import Principal

        metric = MeasurementType(
            id=uuid4(),
            code="temperature",
            name="Temperature",
            quality_rules=[],
            current_version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        actor = Principal(
            id=uuid4(),
            display_name="Quality Admin",
            principal_type="user",
            roles=["admin"],
        )
        mock_db = MagicMock()
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric
        mock_db.query.return_value = metric_query
        mock_db.is_modified.return_value = True

        empty_response = get_metric_quality_rules(
            request=self.request(method="GET"),
            metric_id=metric.id,
            actor=actor,
            db=mock_db,
        )
        assert empty_response.quality_rules == []

        payload = QualityRuleConfigList(
            quality_rules=[
                {
                    "rule": "warmup",
                    "params": {"duration_hours": 0.5},
                    "severity": "info",
                }
            ]
        )
        response = update_metric_quality_rules(
            request=self.request(method="PUT"),
            metric_id=metric.id,
            payload=payload,
            actor=actor,
            db=mock_db,
        )

        assert response.quality_rules[0].rule == "warmup"
        assert metric.quality_rules == [
            {
                "rule": "warmup",
                "params": {"duration_hours": 0.5},
                "severity": "info",
            }
        ]
        assert metric.current_version == 2
        mock_db.commit.assert_called_once()

    @pytest.mark.parametrize(
        "params,message",
        [
            ({"window": 0}, "spike.window must be a positive integer"),
            ({"window": 5, "windwo": 5}, "spike rule does not accept params: windwo"),
        ],
    )
    def test_quality_rule_endpoint_rejects_invalid_params(
        self, params, message, api_client, principal_factory
    ):
        client = api_client(principal=principal_factory(platform_roles=["admin"]), db=MagicMock())
        response = client.put(
            f"/api/metric-types/{uuid4()}/quality-rules",
            json={"quality_rules": [{"rule": "spike", "params": params, "severity": "warn"}]},
        )
        assert response.status_code == 422
        assert message in response.text

    def test_get_metric_history_returns_descending_versions(self):
        from app.api.endpoints.metrics import get_metric_history

        mock_db = MagicMock()
        metric = self._create_mock_metric(code="glucose")
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric

        revisions = [
            MetricRevision(
                measurement_type_id=metric.id,
                version=version,
                changed_by=f"actor-{version}",
                snapshot={"name": f"v{version}"},
                changed_at=datetime.now(timezone.utc),
            )
            for version in (3, 2, 1)
        ]
        revision_query = MagicMock()
        paged_revision_query = revision_query.filter.return_value.order_by.return_value.offset.return_value.limit.return_value  # noqa: E501
        paged_revision_query.all.return_value = revisions
        mock_db.query.side_effect = [metric_query, revision_query]

        result = get_metric_history(
            request=self.request(method="GET"),
            code="glucose",
            page=1,
            page_size=20,
            db=mock_db,
        )

        assert [revision.version for revision in result] == [3, 2, 1]
        assert "metric_revisions.version DESC" in str(
            revision_query.filter.return_value.order_by.call_args.args[0]
        )

    def test_resolve_metrics_separates_known_and_unknown_columns(self):
        from app.api.endpoints.metrics import resolve_metrics
        from app.schemas.metrics import MetricResolveRequest
        from app.services.metric_resolver import ResolveResult

        metric = self._create_mock_metric("ph_online", "Online pH")
        with patch("app.api.endpoints.metrics.MetricResolver") as resolver:
            resolver.return_value.resolve.side_effect = [
                ResolveResult(metric=metric, confidence=100.0, candidates=[(metric, 100.0)]),
                ResolveResult(metric=None, confidence=0.0, candidates=[]),
            ]
            result = resolve_metrics(
                request=self.request(),
                resolve_request=MetricResolveRequest(column_names=["pH", "unknown_column"]),
                db=MagicMock(),
            )
        assert list(result.resolved) == ["pH"]
        assert result.resolved["pH"].code == "ph_online"
        assert result.unresolved == ["unknown_column"]

    def test_update_metric_can_clear_qualifiers(self):
        from app.api.endpoints.metrics import update_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        )
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        update_metric(
            request=self.request(method="PUT"),
            code="test_metric",
            metric_data=MetricUpdate(
                method=None,
                basis=None,
                wavelength=None,
                assay_type=None,
            ),
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.method is None
        assert mock_metric.basis is None
        assert mock_metric.wavelength is None
        assert mock_metric.assay_type is None

    def test_update_metric_partial_update(self):
        from app.api.endpoints.metrics import update_metric
        from app.schemas.metrics import MetricUpdate

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric()
        mock_metric.description = "Original description"
        mock_metric.is_timeseries = True
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        update_data = MetricUpdate(display_name="New Name")

        update_metric(
            actor=TEST_ACTOR,
            request=self.request(method="PUT"),
            code="test_metric",
            metric_data=update_data,
            db=mock_db,
        )

        assert mock_metric.name == "New Name"
        assert mock_metric.description == "Original description"
        assert mock_metric.is_timeseries is True
        assert mock_metric.code == "test_metric"
        assert mock_metric.is_active is True

    def test_fetch_sub_metrics_filters_inactive_children(self):
        from app.api.endpoints.metrics import _fetch_sub_metrics

        mock_db = MagicMock()
        base_query = MagicMock()
        joined_query = MagicMock()
        parent_filtered_query = MagicMock()
        active_filtered_query = MagicMock()
        ordered_query = MagicMock()

        mock_db.query.return_value = base_query
        base_query.join.return_value = joined_query
        joined_query.filter.return_value = parent_filtered_query
        parent_filtered_query.filter.return_value = active_filtered_query
        active_filtered_query.order_by.return_value = ordered_query

        link = MagicMock()
        link.priority = 1
        child_metric = self._create_mock_metric(
            code="child_metric",
            name="Child Metric",
            is_active=True,
        )
        ordered_query.all.return_value = [(link, child_metric)]

        result = _fetch_sub_metrics(mock_db, uuid4())

        assert len(result) == 1
        assert result[0].code == "child_metric"
        assert "measurement_types.is_active IS true" in str(
            parent_filtered_query.filter.call_args.args[0]
        )

    @pytest.mark.parametrize(
        "child_code,message",
        [
            ("parent_metric", "own sub-metric"),
            ("nonexistent_child", "Unknown or inactive sub-metric codes"),
            ("inactive_child", "Unknown or inactive sub-metric codes"),
        ],
    )
    def test_create_metric_rejects_invalid_sub_metrics(self, child_code, message):
        from app.api.endpoints.metrics import create_metric
        from app.schemas.metrics import SubMetricInput
        from fastapi import HTTPException

        db = MagicMock()
        inactive = self._create_mock_metric(code="inactive_child", is_active=False)
        db.query.side_effect = lambda *models: (
            FilteringQuery([inactive]) if models == (MeasurementType,) else MagicMock()
        )

        def assign_identity(obj):
            obj.id = uuid4()
            obj.created_at = obj.updated_at = datetime.now(timezone.utc)

        db.add.side_effect = assign_identity
        with pytest.raises(HTTPException) as exc:
            create_metric(
                request=self.request(),
                metric_data=MetricCreate(
                    display_name="Parent Metric",
                    sub_metrics=[SubMetricInput(code=child_code, priority=1)],
                ),
                actor=TEST_ACTOR,
                db=db,
            )
        assert exc.value.status_code == 422
        assert message in exc.value.detail
        db.commit.assert_not_called()


class TestSubMetricSchemas:
    """Unit tests for sub-metric schema validators."""

    def test_sub_metric_input_rejects_empty_code(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError):
            SubMetricInput(code="", priority=1)

    def test_sub_metric_input_rejects_negative_priority(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError):
            SubMetricInput(code="valid_code", priority=-1)

    def test_metric_create_rejects_duplicate_sub_metric_codes(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError, match="unique"):
            MetricCreate(
                display_name="Test Metric",
                sub_metrics=[
                    SubMetricInput(code="child_a", priority=1),
                    SubMetricInput(code="child_a", priority=2),
                ],
            )

    def test_metric_update_rejects_duplicate_sub_metric_codes(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError, match="unique"):
            MetricUpdate(
                sub_metrics=[
                    SubMetricInput(code="child_a", priority=1),
                    SubMetricInput(code="child_a", priority=2),
                ]
            )
