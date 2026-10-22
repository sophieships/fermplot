"""Run export bundle members and upload series data match committed golden files.

Both outputs come from the value-fidelity ``timestamped.csv`` corpus ingested through
the upload endpoint. Before comparison, values that differ between two databases built
from the same migrations are replaced, each by an ordinal of first appearance so that
repeated references stay visibly equal:

- every UUID, since rows get ``uuid4`` primary keys;
- every ``acquisition-v1`` series id, which hashes acquisition and catalog ids;
- every ``catalog_fingerprint``, which hashes catalog row ids and creation times;
- the bundle's ``generated_at`` and the run's ``updated_at``, which are wall-clock times.

The archive container is not pinned because zip member headers carry the write time,
and the audit member is not requested because its rows are hash-chained over
wall-clock times.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from tests.value_fidelity_oracle import API_KEY, FILE_SPECS, ingest_file

pytestmark = pytest.mark.integration

GOLDEN_DIR = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "golden"
CORPUS = "timestamped.csv"
TARGET = "golden-exports"
COMPONENTS = "metadata,timeseries,assays,events,phases,sources"
VOLATILE = re.compile(
    r"(?P<uuid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"|(?P<series>acquisition-v1:[0-9a-f]{64})"
    r'|(?P<catalog>catalog_fingerprint"+: ?"+)[0-9a-f]{64}'
    r'|(?P<clock>"(?:generated_at|updated_at)": )"[^"]+"'
)


class _Ordinals:
    """Replace each volatile value with a placeholder numbered by first appearance."""

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, int]] = {}

    def __call__(self, text: str) -> str:
        return VOLATILE.sub(self._placeholder, text)

    def _ordinal(self, kind: str, value: str) -> int:
        seen = self._seen.setdefault(kind, {})
        return seen.setdefault(value, len(seen) + 1)

    def _placeholder(self, match: re.Match[str]) -> str:
        if match["uuid"]:
            return f"00000000-0000-4000-8000-{self._ordinal('uuid', match['uuid']):012d}"
        if match["series"]:
            return f"acquisition-v1:series-{self._ordinal('series', match['series'])}"
        if match["catalog"]:
            value = match.group(0)[len(match["catalog"]) :]
            return f"{match['catalog']}catalog-{self._ordinal('catalog', value)}"
        return f'{match["clock"]}"wall-clock"'


def _get(client, path: str):
    response = client.get(path, headers={"X-Api-Key": API_KEY})
    assert response.status_code == 200, response.text
    return response


def test_run_export_bundle_members_match_the_golden_files(
    requires_postgres, client, monkeypatch, golden
):
    ingest_file(client, CORPUS, setenv=monkeypatch.setenv)
    run_id = FILE_SPECS[CORPUS]["run_id"]

    bundle = _get(client, f"/api/runs/{run_id}/export?include={COMPONENTS}").content
    archive = zipfile.ZipFile(io.BytesIO(bundle))
    normalize = _Ordinals()
    for member in sorted(archive.namelist()):
        golden(GOLDEN_DIR / "run-export" / member, normalize(archive.read(member).decode()), TARGET)


def test_upload_series_data_matches_the_golden_file(
    requires_postgres, client, monkeypatch, golden
):
    accepted = ingest_file(client, CORPUS, setenv=monkeypatch.setenv)

    payload = _get(client, f"/api/data/{accepted['file_id']}").json()
    document = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    golden(GOLDEN_DIR / "series-data.json", _Ordinals()(document), TARGET)
