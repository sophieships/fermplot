# Tagged releases

This document says which commit a tagged release marks and how the release gets its
number. A deploy to alpha is not a tagged release: alpha runs the `sha-<short>` images of
a commit on main ([deploy-production.md](deploy-production.md) (g)).

## What a tag marks

A tag `vMAJOR.MINOR.PATCH` marks a commit that alpha runs and that passed the alpha smoke
check. The GitHub release of the tag holds the notes. A release is source only: no image
or package carries the release number. The images of the tagged commit are its
`sha-<short>` images.

Each part of the number is a whole number without a leading zero, so 0.10.0 follows
0.9.0. A new minor sets the patch to 0. A new major sets the minor and the patch to 0.

## The next number

The number tells the person who upgrades what the upgrade needs. Three facts about the
commits since the previous tag set it:

- **Data generation**: `DATA_GENERATION` in `backend/app/core/data_generation.py`
  changed. A database of the previous release does not upgrade in place.
- **Migration**: the commits add an Alembic revision to `backend/alembic/versions/`.
- **Feature**: a commit has the type `feat`.

Before 1.0.0:

| Since the previous tag | Next number |
| --- | --- |
| The data generation changed | Minor. The notes say first that the database does not upgrade in place |
| A migration or a feature | Minor |
| Neither | Patch |

From 1.0.0:

| Since the previous tag | Next number |
| --- | --- |
| The data generation changed, or an API change breaks an existing caller | Major |
| A migration or a feature | Minor |
| Neither | Patch |

Check out the commit to tag, then run:

```bash
prev=$(git describe --tags --abbrev=0 --match 'v*' HEAD)
git diff --quiet "$prev" HEAD -- backend/app/core/data_generation.py || echo "data generation changed"
git diff --name-only --diff-filter=A "$prev" HEAD -- backend/alembic/versions
git log --no-merges --format=%s "$prev..HEAD" | grep -E '^feat[(!:]'
```

The tags `v1.0.0-rc.1`, `v1.0.0-rc.2` and so on mark the release candidates before
1.0.0. Outside users run a release candidate to find what still breaks.

## Patch releases

Every tag marks a commit on main, because `make publish-images` publishes only a commit
that passed CI on main or the merge train. There are no release branches. A fix ships in
the next release, and that release is a patch release only when no commit since the
previous tag needs a minor.

[SECURITY.md](../../SECURITY.md) lists the releases that get fixes.
