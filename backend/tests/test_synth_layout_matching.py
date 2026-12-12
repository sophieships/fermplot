"""A later file of every generated layout matches the layout reviewed on the first exactly."""

import pytest

from app.core.layout_profile.executor import execute
from app.core.layout_profile.fingerprint import fingerprint_layout
from app.core.layout_profile.matching import Known
from scripts.synth_data.layouts import WORKBOOK_LAYOUTS, Layout, answers, files, render
from scripts.synth_data.run_table import RunTable
from tests.synth_layout_fixtures import matched, renamed, twin_files
from tests.synth_layout_fixtures import preview as preview

pytestmark = pytest.mark.synth


def _fingerprint(data: bytes, answer) -> str:
    result = execute(data, answer.profile, timezone=answer.timezone)
    assert result["success"], (result.get("error_code"), result.get("error"))
    return fingerprint_layout(result["metadata"]["layout_signature"])


@pytest.mark.parametrize("layout", list(Layout))
def test_a_twin_file_shares_the_fingerprint_and_matches_only_exactly(
    preview: list[RunTable], layout: Layout
) -> None:
    """Files that differ only in values, dates and preamble values are one layout."""
    held = files(preview, layout)[0]
    first, second = twin_files(held, layout)
    answer = answers(held, layout)[0]
    reviewed = _fingerprint(first, answer)

    found = matched(
        second, [Known("reviewed", answer.profile, reviewed)], workbook=layout in WORKBOOK_LAYOUTS
    )

    assert _fingerprint(second, answer) == reviewed
    assert list(found.exact) == ["reviewed"]
    assert fingerprint_layout(found.exact["reviewed"]) == reviewed
    assert found.partial == {}


def test_a_renamed_header_is_a_partial_match_whose_only_new_header_is_the_renamed_one(
    preview: list[RunTable],
) -> None:
    held = files(preview, Layout.TIDY)[0]
    answer = answers(held, Layout.TIDY)[0]
    first = render(held, Layout.TIDY)
    second = render([renamed(run) for run in held], Layout.TIDY)
    header = set(answer.profile.header.find)

    found = matched(
        second, [Known("reviewed", answer.profile, _fingerprint(first, answer))], workbook=False
    )

    adapted = found.partial["reviewed"]
    assert found.exact == {}
    assert (len(adapted.new), len(adapted.absent)) == (1, 1)
    assert adapted.new[0].startswith(adapted.absent[0]) and adapted.new[0].endswith(" probe")
    assert set(adapted.known) == header - set(adapted.absent)
    assert adapted.layout is not None
    assert execute(second, adapted.layout, timezone=answer.timezone)["success"]
