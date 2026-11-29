"""Run the pinned guard with diagnostics for new cross-feature exceptions."""

import sys
from unittest.mock import patch

from repo_gates import cli, gitio, guard
from repo_gates.guard import loosenings


def describe_new_edges(old, new, merge_base, head, old_steps, new_steps):
    """Name additions using the revisions the guard already compared."""
    found = loosenings(old, new, merge_base, head, old_steps, new_steps)
    edge_list = old.metrics and old.metrics.ignore_lists.get(
        "cross_feature_import_edges"
    )
    if edge_list is None or not found:
        return found

    path = edge_list.options["file"]
    before = gitio.read_file(merge_base, path)
    after = gitio.read_file(head, path)
    if before is not None and after is not None:
        added = set(after.decode().splitlines()) - set(before.decode().splitlines())
        found.extend(
            f"cross-feature import exception added: {edge}" for edge in sorted(added)
        )
    return found


if __name__ == "__main__":
    with patch.object(guard, "loosenings", describe_new_edges):
        raise SystemExit(cli.main(["guard", *sys.argv[1:]]))
