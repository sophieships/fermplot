"""The host journal proves a boot id an earlier boot of this host, or the release refuses."""

import json
import subprocess
from uuid import UUID

import pytest

from app.workers import stranded_release
from app.workers.stranded_release import (
    Journalctl,
    JournalUnreadable,
    listed_boots,
    previous_boot_refusal,
)
from tests.response_fixtures import FakeJournal, plain_boot_list

pytestmark = pytest.mark.core

EARLIER = UUID("8b0b6a2a1e4f4c3a9b6d1f2e3a4b5c6d")
LAST = UUID("0f1e2d3c4b5a69788796a5b4c3d2e1f0")
CURRENT = UUID("3c9d2e7f5a1b4c8d9e0f1a2b3c4d5e6f")
STRANGER = UUID("aaaaaaaabbbbccccddddeeeeeeeeeeee")
JSON_LIST = json.dumps([
    {"index": -2, "boot_id": EARLIER.hex, "first_entry": 1, "last_entry": 2},
    {"index": -1, "boot_id": LAST.hex, "first_entry": 3, "last_entry": 4},
    {"index": 0, "boot_id": CURRENT.hex, "first_entry": 5, "last_entry": 6},
])
LEGACY_PLAIN = (
    f"-1 {LAST.hex} Mon 2026-11-02 08:11:02 UTC—Wed 2026-11-04 19:40:13 UTC\n"
    f" 0 {CURRENT.hex} Wed 2026-11-04 19:41:00 UTC—Sat 2026-11-07 10:00:00 UTC\n"
)


@pytest.mark.parametrize(
    "output,boots",
    [
        (JSON_LIST, [EARLIER, LAST, CURRENT]),
        (plain_boot_list(EARLIER, LAST, CURRENT), [EARLIER, LAST, CURRENT]),
        (LEGACY_PLAIN, [LAST, CURRENT]),
        (plain_boot_list(CURRENT), [CURRENT]),
        ("No journal files were found.\n", []),
        ("[]", []),
    ],
    ids=["json", "plain", "plain without header", "one boot", "no journal", "empty json"],
)
def test_the_boot_list_names_every_boot_in_either_format(output, boots):
    assert listed_boots(output) == boots


@pytest.mark.parametrize("listing", [JSON_LIST, plain_boot_list(EARLIER, LAST, CURRENT)])
@pytest.mark.parametrize("boot", [EARLIER, LAST])
def test_a_listed_earlier_boot_is_proven(listing, boot):
    assert previous_boot_refusal(FakeJournal(listing), boot, CURRENT) is None


@pytest.mark.parametrize(
    "listing,boot,reason",
    [
        (JSON_LIST, CURRENT, "it is the current boot"),
        (JSON_LIST, STRANGER, "does not list it as a boot of this host"),
        (plain_boot_list(CURRENT), LAST, "keeps no earlier boots"),
        ("No journal files were found.\n", LAST, "keeps no earlier boots"),
        (JournalUnreadable("Failed to open journal"), LAST, "cannot be read (Failed to open journal)"),
        ('[{"index": 0}]', LAST, "cannot be read"),
        ('[{"index": 0, "boot_id": "nothex"}]', LAST, "cannot be read"),
    ],
    ids=["current", "unlisted", "volatile", "no journal", "unreadable", "no boot id", "bad boot id"],
)
def test_a_boot_the_journal_does_not_prove_earlier_is_refused_with_the_reason(listing, boot, reason):
    assert reason in previous_boot_refusal(FakeJournal(listing), boot, CURRENT)


def _journalctl(monkeypatch, outcomes):
    calls = []

    def run(command, **_kwargs):
        calls.append(command[1:])
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(command, *outcome)

    monkeypatch.setattr(stranded_release.subprocess, "run", run)
    return calls


def test_journalctl_falls_back_to_the_plain_list_where_json_is_refused(monkeypatch):
    calls = _journalctl(monkeypatch, [(1, "", "unknown output mode"), (0, LEGACY_PLAIN, "")])

    assert listed_boots(Journalctl().list_boots()) == [LAST, CURRENT]
    assert calls == [["--list-boots", "--no-pager", "--output=json"], ["--list-boots", "--no-pager"]]


@pytest.mark.parametrize(
    "outcomes,message",
    [
        ([(1, "", "denied"), (1, "", "Failed to open journal")], "Failed to open journal"),
        ([FileNotFoundError(2, "No such file or directory")], "No such file or directory"),
    ],
)
def test_journalctl_that_cannot_list_boots_is_unreadable(monkeypatch, outcomes, message):
    _journalctl(monkeypatch, outcomes)

    with pytest.raises(JournalUnreadable, match=message):
        Journalctl().list_boots()
