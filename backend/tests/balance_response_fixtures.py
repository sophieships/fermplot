"""Response authoring payloads shared by the balance API tests."""


def balance_spec(method, **roles):
    return {
        "schema_version": 2,
        "inputs": {
            role: {"metric_id": str(metric), "source_kind": "assay_results"}
            for role, metric in roles.items()
        },
        "calculation": {"method": method, "parameters": {"max_bracket_gap_hours": 1.0}},
    }
