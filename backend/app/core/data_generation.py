"""The shape of stored data this release can read.

Bump ``DATA_GENERATION`` when a release cannot read data that the previous release
wrote. ``scripts/ops/deploy.sh`` refuses to deploy across a change in place; until the
first real user the remedy is a slot rebuild (docs/ops/empty-database-bootstrap.md).
"""

DATA_GENERATION = 3


if __name__ == "__main__":
    print(DATA_GENERATION)
