"""Extend the catalog with gas flows and whole-vessel rates (#2510).

Register the mol/h root and ten exact gas references. Reuse a reference only with its
exact direct conversion. Remove aliases in the molar-flow tree and retire L/min after
moving airflow to mol/h. Refuse retirement if any other live unit reference remains.

Airflow evidence recorded against L/min and evidence on an extended molar-flow tree
need reprocessing or review. Pin revised profile rules again and register and activate
a pilot plan against the new catalog. Alpha needs no corpus reload or airflow restamp.

Downgrade restores prior metric catalog values from revision snapshots and registers L/min.
A species or reporting basis edited after upgrade stays when the previous schema accepts it.
It retains molar-flow units because the preceding schema can store them and observations may use them.

Revision ID: gas_flow_kinds_20261130_01
Revises: quantity_kinds_20261127_01
Create Date: 2026-11-30
"""

from fractions import Fraction

import sqlalchemy as sa
from alembic import op

revision = "gas_flow_kinds_20261130_01"
down_revision = "quantity_kinds_20261127_01"
branch_labels = None
depends_on = None

_GAS_CONSTANT = Fraction("8.314462618")
_ATM = 101325
_MOLAR_FLOW = ("mol/h", "moles per hour", "molar_flow")
_REFERENCES = (
    ("NL/{} 0°C 1 atm", "normal liters per {} at 0 °C and 101.325 kPa", "0", _ATM),
    ("SL/{} 20°C 1 atm", "standard liters per {} at 20 °C and 101.325 kPa", "20", _ATM),
    ("SL/{} 21.1°C 1 atm", "standard liters per {} at 21.1 °C and 101.325 kPa", "21.1", _ATM),
    ("SL/{} 25°C 1 atm", "standard liters per {} at 25 °C and 101.325 kPa", "25", _ATM),
    ("SL/{} 20°C 100 kPa", "standard liters per {} at 20 °C and 100 kPa", "20", 100000),
)
_LITRES_PER_MINUTE = ("L/min", "liters per minute", "volumetric_flow")
_AIRFLOW_DESCRIPTIONS = ("Air flow rate in liters per minute", "Air flow into the vessel")
_UPGRADE_NOTE = f"Quantity kind {{kind}} (revision {revision})"
_CLASSIFICATION = (
    ("airflow_lpm", "inlet_gas_flow", None),
    ("airflow_setpoint", "inlet_gas_flow_setpoint", None),
    ("o2_flow", "inlet_gas_flow", None),
    ("o2_flow_setpoint", "inlet_gas_flow_setpoint", None),
    ("co2_flow", "inlet_gas_flow", None),
    ("co2_flow_setpoint", "inlet_gas_flow_setpoint", None),
    ("off_gas_flow", "outlet_gas_flow", None),
    ("analyser_sample_flow", "analyser_sample_flow", None),
    ("vessel_our", "vessel_consumption_rate", "oxygen"),
    ("vessel_cer", "vessel_evolution_rate", "carbon_dioxide"),
)

_CLASSIFIED_SPECIES = {code: species for code, _, species in _CLASSIFICATION}


def _key(symbol: str) -> str:
    return symbol.strip().replace("µ", "μ")


def _unit_id(bind, symbol: str):
    return bind.execute(
        sa.text("SELECT id FROM units WHERE symbol = :symbol"), {"symbol": symbol}
    ).scalar_one_or_none()


def _catalog_units(bind):
    rows = bind.execute(
        sa.text(
            "SELECT id, symbol, base_unit_id, conversion_factor_numerator AS numerator, "
            "conversion_factor_denominator AS denominator, "
            "conversion_offset_numerator AS offset FROM units ORDER BY symbol"
        )
    ).all()
    return {row.symbol: row for row in rows}


def _check_symbol_claims(units, spellings: dict[str, str]) -> None:
    for symbol in units:
        claimed = spellings.get(_key(symbol))
        if claimed is not None and claimed != symbol:
            raise RuntimeError(f"Unit {symbol!r} already claims the {claimed!r} spelling")


def _insert_unit(bind, symbol, name, unit_type, base_id=None, factor=None):
    return bind.execute(
        sa.text(
            "INSERT INTO units (symbol, name, unit_type, base_unit_id, "
            "conversion_factor_numerator, conversion_factor_denominator) "
            "VALUES (:symbol, :name, :unit_type, :base_id, :numerator, :denominator) RETURNING id"
        ),
        {
            "symbol": symbol, "name": name, "unit_type": unit_type, "base_id": base_id,
            "numerator": None if factor is None else factor.numerator,
            "denominator": None if factor is None else factor.denominator,
        },
    ).scalar_one()


def _gas_units() -> list[tuple[str, str, Fraction]]:
    units = []
    for symbol, name, celsius, pascal in _REFERENCES:
        per_hour = Fraction(pascal) / (_GAS_CONSTANT * (Fraction("273.15") + Fraction(celsius)))
        per_hour /= 1000
        units.append((symbol.format("min"), name.format("minute"), per_hour * 60))
        units.append((symbol.format("h"), name.format("hour"), per_hour))
    return units


def _prepare_molar_flow_catalog(bind):
    root_symbol, _, unit_type = _MOLAR_FLOW
    references = _gas_units()
    allowed_symbols = {root_symbol, *(symbol for symbol, _, _ in references)}
    units = _catalog_units(bind)
    registered = {symbol: unit for symbol, unit in units.items() if symbol in allowed_symbols}
    root = registered.get(root_symbol)
    root_id = None if root is None else root.id
    problems = []
    if root is not None and (
        root.base_unit_id is not None
        or (root.numerator, root.denominator) not in ((None, None), (1, 1))
        or root.offset
    ):
        problems.append(
            f"Existing unit {root_symbol!r} ({root.id}) must be a root with an identity transform"
        )
    for symbol, _, factor in references:
        unit = registered.get(symbol)
        if unit is not None and (
            root_id is None
            or unit.base_unit_id != root_id
            or (unit.numerator, unit.denominator) != (factor.numerator, factor.denominator)
            or unit.offset
        ):
            problems.append(
                f"Existing unit {symbol!r} ({unit.id}) has no direct zero-offset conversion "
                f"to {root_symbol!r} by {factor}"
            )
    tree = bind.execute(
        sa.text(
            "WITH RECURSIVE molar_flow AS ("
            "SELECT id, symbol FROM units WHERE id = :root_id "
            "UNION "
            "SELECT child.id, child.symbol FROM units child "
            "JOIN molar_flow parent ON child.base_unit_id = parent.id"
            ") SELECT symbol FROM molar_flow ORDER BY symbol"
        ),
        {"root_id": root_id},
    ).scalars()
    unregistered = ", ".join(repr(symbol) for symbol in tree if symbol not in allowed_symbols)
    if unregistered:
        problems.append(f"Unregistered units in the {root_symbol!r} tree: {unregistered}")
    if problems:
        raise RuntimeError(". ".join(problems) + ". Reconcile these units before upgrading")

    spellings = {_key(symbol): symbol for symbol in allowed_symbols}
    legacy_symbol = _LITRES_PER_MINUTE[0]
    _check_symbol_claims(units, spellings | {_key(legacy_symbol): legacy_symbol})
    bind.execute(
        sa.text("DELETE FROM unit_aliases WHERE unit_id = ANY(:unit_ids)"),
        {"unit_ids": [unit.id for unit in registered.values()]},
    )
    for alias in bind.execute(sa.text("SELECT alias, unit_id FROM unit_aliases ORDER BY alias")):
        if _key(alias.alias) in spellings:
            raise RuntimeError(f"Alias {alias.alias!r} already names unit {alias.unit_id}")
    if root_id is None:
        root_id = _insert_unit(bind, *_MOLAR_FLOW)
    for symbol, name, factor in references:
        if symbol not in registered:
            _insert_unit(bind, symbol, name, unit_type, root_id, factor)
    return root_id


def _restore_liters_per_minute(bind):
    symbol, name, unit_type = _LITRES_PER_MINUTE
    units = _catalog_units(bind)
    _check_symbol_claims(units, {_key(symbol): symbol})
    existing = units.get(symbol)
    if existing is None:
        return _insert_unit(bind, symbol, name, unit_type)
    if existing.base_unit_id is not None:
        raise RuntimeError(f"Existing unit {symbol!r} ({existing.id}) converts to another unit")
    return existing.id


def _prior_identity(row, snapshot: dict) -> tuple[str | None, str | None]:
    """Return the species and reporting basis a downgrade leaves on a reclassified metric.

    A value the upgrade wrote returns to its snapshot. A later edit stays when the previous
    schema accepts it: a species where the snapshot had one, and a reporting basis that
    differs from the species. Otherwise both return to the snapshot.
    """
    prior_species, prior_reported = snapshot.get("species"), snapshot.get("reported_as")
    written_species = _CLASSIFIED_SPECIES.get(row.code)
    written_reported = (
        None if written_species is None or prior_reported == written_species else prior_reported
    )
    species = prior_species if row.species == written_species else row.species
    reported_as = prior_reported if row.reported_as == written_reported else row.reported_as
    accepted = (species is None) == (prior_species is None) and (
        reported_as is None or (species is not None and reported_as != species)
    )
    return (species, reported_as) if accepted else (prior_species, prior_reported)


def _record_revision(bind, metric_id, note: str) -> None:
    bind.execute(
        sa.text("""
            INSERT INTO metric_revisions
                (measurement_type_id, version, changed_by, snapshot, change_note)
            SELECT id, current_version, :changed_by, jsonb_build_object(
                'code', code, 'name', name, 'description', description,
                'default_unit_id', default_unit_id, 'default_unit_symbol', (
                    SELECT symbol FROM units WHERE id = parent.default_unit_id
                ), 'data_type', data_type,
                'valid_range_min', valid_range_min, 'valid_range_max', valid_range_max,
                'quality_rules', quality_rules, 'metadata_schema', metadata_schema,
                'method', method, 'basis', basis, 'wavelength', wavelength, 'assay_type', assay_type,
                'is_timeseries', is_timeseries, 'alternative_names', alternative_names,
                'measurement_category', measurement_category, 'is_active', is_active,
                'is_reviewed', is_reviewed, 'analysis_role', analysis_role,
                'quantity_kind', quantity_kind, 'species', species, 'reported_as', reported_as,
                'sub_metrics', COALESCE((
                    SELECT jsonb_agg(jsonb_build_object('code', child.code, 'priority', link.priority)
                                     ORDER BY link.priority, child.code)
                    FROM metric_hierarchies link
                    JOIN measurement_types child ON child.id = link.child_metric_id
                    WHERE link.parent_metric_id = parent.id
                ), '[]'::jsonb)
            ), :note
            FROM measurement_types parent WHERE id = :id
        """),
        {"id": metric_id, "changed_by": f"alembic {revision}", "note": note},
    )


def _classify(bind, code: str, kind: str, species: str | None, litres, moles) -> None:
    metric_id = bind.execute(
        sa.text("SELECT id FROM measurement_types WHERE code = :code"), {"code": code}
    ).scalar_one_or_none()
    if metric_id is None:
        return
    _record_revision(bind, metric_id, _UPGRADE_NOTE.format(kind=kind))
    bind.execute(
        sa.text("""
            UPDATE measurement_types
            SET quantity_kind = :kind, species = CAST(:species AS varchar),
                reported_as = CASE
                    WHEN CAST(:species AS varchar) IS NULL OR reported_as = :species THEN NULL
                    ELSE reported_as
                END,
                default_unit_id = CASE
                    WHEN code = :airflow AND (default_unit_id IS NULL OR default_unit_id = :litres)
                    THEN :moles ELSE default_unit_id
                END,
                description = CASE
                    WHEN code = :airflow AND description = :old THEN :new ELSE description
                END,
                current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = :id
        """),
        {
            "id": metric_id, "kind": kind, "species": species,
            "airflow": "airflow_lpm", "litres": litres, "moles": moles,
            "old": _AIRFLOW_DESCRIPTIONS[0], "new": _AIRFLOW_DESCRIPTIONS[1],
        },
    )


def _retire_liters_per_minute(bind, unit_id) -> None:
    bind.execute(sa.text("""
        CREATE FUNCTION pg_temp.gas_flow_unit_references(retired_unit uuid) RETURNS SETOF text
        LANGUAGE plpgsql AS $$
        DECLARE
            ref record;
            in_use boolean;
        BEGIN
            FOR ref IN
                SELECT c.conrelid::regclass AS relation, a.attname AS column_name
                FROM pg_constraint c JOIN pg_attribute a
                    ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
                WHERE c.contype = 'f' AND c.confrelid = 'public.units'::regclass
                    AND c.conparentid = 0 AND c.confdeltype <> 'c' ORDER BY 1, 2
            LOOP
                EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s WHERE %I = $1)',
                               ref.relation, ref.column_name) INTO in_use USING retired_unit;
                IF in_use THEN
                    RETURN NEXT format('%s.%I', ref.relation, ref.column_name);
                END IF;
            END LOOP;
        END;
        $$
    """))
    users = bind.execute(
        sa.text("SELECT pg_temp.gas_flow_unit_references(:id)"), {"id": unit_id}
    ).scalars().all()
    bind.execute(sa.text("DROP FUNCTION pg_temp.gas_flow_unit_references(uuid)"))
    if users:
        raise RuntimeError(
            f"Unit 'L/min' ({unit_id}) is still referenced by {', '.join(users)}; "
            "reprocess or delete those rows first"
        )
    bind.execute(sa.text("DELETE FROM units WHERE id = :id"), {"id": unit_id})


def _lock() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Use the frozen species catalog key so revision discovery needs no app imports.
    op.execute("SELECT pg_advisory_xact_lock(2374217051594127590)")
    op.execute("LOCK TABLE units, unit_aliases IN SHARE ROW EXCLUSIVE MODE")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")


def upgrade() -> None:
    """Add gas kinds and units, classify metrics, and replace L/min on airflow."""
    _lock()
    bind = op.get_bind()
    op.execute("""
        ALTER TABLE measurement_types
            DROP CONSTRAINT chk_measurement_types_quantity_kind,
            DROP CONSTRAINT chk_measurement_types_species_pairing,
            ADD CONSTRAINT chk_measurement_types_quantity_kind CHECK (quantity_kind IN (
                'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                'optical_density', 'vessel_consumption_rate', 'vessel_evolution_rate', 'volume', 'cumulative_volume_withdrawn', 'vessel_mass',
                'bottle_mass', 'density', 'cumulative_mass_delivered', 'cumulative_volume_delivered',
                'inlet_gas_flow', 'inlet_gas_flow_setpoint', 'outlet_gas_flow', 'analyser_sample_flow'
            )),
            ADD CONSTRAINT chk_measurement_types_species_pairing CHECK (
                (species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN (
                    'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                    'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                    'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                    'optical_density', 'vessel_consumption_rate', 'vessel_evolution_rate'
                ))
            )
    """)
    moles = _prepare_molar_flow_catalog(bind)
    litres = _unit_id(bind, _LITRES_PER_MINUTE[0])
    for code, kind, species in _CLASSIFICATION:
        _classify(bind, code, kind, species, litres, moles)
    if litres is not None:
        _retire_liters_per_minute(bind, litres)


def downgrade() -> None:
    """Restore the previous metric catalog values and quantity-kind constraints."""
    _lock()
    bind = op.get_bind()
    litres = _restore_liters_per_minute(bind)
    moles = _unit_id(bind, _MOLAR_FLOW[0])
    kinds = {kind for _, kind, _ in _CLASSIFICATION}
    rows = bind.execute(
        sa.text("""
            SELECT m.id, m.code, m.quantity_kind, m.species, m.reported_as, m.default_unit_id,
                   m.description, prior.snapshot
            FROM measurement_types m
            LEFT JOIN LATERAL (
                SELECT r.snapshot, r.change_note
                FROM metric_revisions r
                WHERE r.measurement_type_id = m.id AND r.changed_by = :changed_by
                ORDER BY r.version DESC LIMIT 1
            ) prior ON prior.change_note = ANY(:upgrade_notes)
            WHERE m.quantity_kind = ANY(:kinds) OR prior.snapshot ->> 'code' = :airflow
            ORDER BY m.code
        """),
        {
            "airflow": "airflow_lpm",
            "changed_by": f"alembic {revision}",
            "upgrade_notes": [_UPGRADE_NOTE.format(kind=kind) for kind in sorted(kinds)],
            "kinds": sorted(kinds),
        },
    ).all()
    old_description, new_description = _AIRFLOW_DESCRIPTIONS
    for row in rows:
        snapshot = row.snapshot or {}
        prior_symbol = snapshot.get("default_unit_symbol")
        airflow = snapshot.get("code") == "airflow_lpm"
        restore_kind = row.quantity_kind in kinds
        restore_default = (
            airflow and moles is not None and row.default_unit_id == moles
            and prior_symbol in (None, _LITRES_PER_MINUTE[0])
        )
        restore_description = (
            airflow and row.description == new_description
            and snapshot.get("description") == old_description
        )
        if not (restore_kind or restore_default or restore_description):
            continue
        prior_default = litres if prior_symbol == _LITRES_PER_MINUTE[0] else None
        species, reported_as = (
            _prior_identity(row, snapshot) if restore_kind else (row.species, row.reported_as)
        )
        _record_revision(bind, row.id, f"Quantity catalog (revision {revision} downgrade)")
        bind.execute(
            sa.text("""
                UPDATE measurement_types
                SET quantity_kind = :kind, species = :species, reported_as = :reported_as,
                    default_unit_id = :default_unit, description = :description,
                    current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = :id
            """),
            {
                "id": row.id,
                "kind": snapshot.get("quantity_kind") if restore_kind else row.quantity_kind,
                "species": species,
                "reported_as": reported_as,
                "default_unit": prior_default if restore_default else row.default_unit_id,
                "description": old_description if restore_description else row.description,
            },
        )
    op.execute("""
        ALTER TABLE measurement_types
            DROP CONSTRAINT chk_measurement_types_quantity_kind,
            DROP CONSTRAINT chk_measurement_types_species_pairing,
            ADD CONSTRAINT chk_measurement_types_quantity_kind CHECK (quantity_kind IN (
                'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                'optical_density', 'volume', 'cumulative_volume_withdrawn', 'vessel_mass',
                'bottle_mass', 'density', 'cumulative_mass_delivered', 'cumulative_volume_delivered'
            )),
            ADD CONSTRAINT chk_measurement_types_species_pairing CHECK (
                (species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN (
                    'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                    'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                    'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                    'optical_density'
                ))
            )
    """)
