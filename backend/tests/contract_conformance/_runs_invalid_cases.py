"""Schema-invalid run request bodies accepted by scoped commands."""

PINS = [
    {'id': 'runs-66', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'end_ts_utc': 30}, 'status': 200, 'response': {'receipt_id': '69ff2b77-78dd-4917-8e46-76384ca27a2c', 'operation': 'run.phase.update', 'idempotency_key': '5261d111-ec31-4ee2-9327-fe4a0ae37fb7', 'status_code': 200, 'committed_at': '2026-10-28T17:48:17.550323Z', 'result': {'kind': 'process_phase', 'id': 'ee427b94-db73-490d-8f21-795c666747c9', 'data_revision': '33'}}, 'missing': False, 'issue': 1702, 'failure_class': 'accepts-invalid'},
    {'id': 'runs-72', 'method': 'PUT', 'path': '/api/runs/{run_id}/phases/{phase_id}', 'query': [], 'body': {'start_time_hours': False}, 'status': 200, 'response': {'receipt_id': '4a99f487-a20f-49cb-b2aa-53abd1e6354e', 'operation': 'run.phase.update', 'idempotency_key': '740f8e36-8ad6-4d3b-8f62-a2eb0c800166', 'status_code': 200, 'committed_at': '2026-10-28T19:00:09.368421Z', 'result': {'kind': 'process_phase', 'id': 'ec6b0ac6-b36f-4786-9b9a-5bfb82808197', 'data_revision': '28'}}, 'missing': False, 'issue': 'TBD', 'failure_class': 'accepts-invalid'},
]
