"""Shipped machinery for loading a generated synthetic corpus into a workspace.

Nothing is re-exported here: ``loader`` reaches the ingestion pipeline and an
engine, while ``manifest`` and ``fingerprint`` are imported by the generator,
which runs with no database configured.
"""
