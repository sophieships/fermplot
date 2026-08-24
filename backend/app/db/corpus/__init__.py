"""Shipped machinery for loading a generated synthetic corpus into a workspace.

Generation and simulation stay in ``backend/scripts``; only the loading half
lives here, because ``docker/backend/Dockerfile`` copies ``app/`` and nothing
else. :mod:`app.db.load_demo_corpus` is the operator entrypoint.

Nothing is re-exported at package level on purpose: :mod:`app.db.corpus.loader`
reaches the ingestion pipeline and therefore an engine, while
:mod:`app.db.corpus.manifest` and :mod:`app.db.corpus.fingerprint` are pure and
are imported by the generator, which runs with no database configured.
"""
