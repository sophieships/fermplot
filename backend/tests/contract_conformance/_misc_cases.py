"""Request conditions for confirmed scientific-query and template refusals."""

from urllib.parse import unquote

from tests.contract_conformance._harness import body_is_invalid


def _template_slots(case, response):
    if (case.operation.path not in {"/api/templates/{key}/preview", "/api/templates/{key}/instantiate"}
            or unquote((case.path_parameters or {}).get("key", "")) != "run-comparison:v1"
            or response.status_code != 422):
        return False
    detail = response.json().get("detail")
    if ((isinstance(case.body, bytes) and body_is_invalid(case))
            or (isinstance(case.body, dict) and "bindings" not in case.body)):
        return detail == {"code": "invalid_template_request"}
    if isinstance(case.body, dict) and isinstance(case.body.get("bindings"), dict):
        run_ids = case.body["bindings"].get("run_ids")
        if (isinstance(run_ids, list) and len(run_ids) == 1
                and detail == {"code": "template_slot_too_small", "slot": "run_ids", "allowed": 2}):
            return True
    if not isinstance(detail, dict) or not isinstance(detail.get("slots"), list) or not detail["slots"]:
        return False
    allowed = {"template_binding_incomplete": {"metric_id", "narrative", "run_ids", "title"},
               "template_slot_unknown": {"experiment_id", "response_id"}}
    return detail.get("code") in allowed and set(detail["slots"]) <= allowed[detail["code"]]



def _query_validation(case, response):
    if (case.operation.path not in {"/api/scientific-queries", "/api/scientific-queries/estimate"}
            or not isinstance(case.body, dict)
            or response.status_code != 422
            or response.json() != {"detail": {"code": "invalid_scientific_query"}}):
        return False
    if case.body.get("kind") == "table":
        return (((isinstance(case.body.get("factor_version_ids"), list)
                  or case.body.get("group_by") == "treatment")
                 and case.body.get("condition_kind") is None)
                or (isinstance(case.body.get("sort"), dict)
                    and case.body.get("sort_response_id") is not None))
    quality = case.body.get("quality")
    return (case.body.get("kind") == "series" and isinstance(quality, list)
            and all(isinstance(value, str) for value in quality)
            and len(quality) != len(set(quality)))

