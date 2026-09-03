FermPlot Database Documentation
===============================

Model reference generated from the SQLAlchemy model docstrings in ``app.models``.
Build with ``make html`` in ``backend/docs/sphinx``; the running backend serves the result
at ``/api/docs/database`` and the live schema at ``/api/docs/schema``.

.. toctree::
   :maxdepth: 2
   :caption: Database Schema:

   database/index
   database/models

The schema is built by the frozen Alembic baseline ``pre_user_20260827_01`` plus every
revision appended since; see ``backend/docs/DATABASE.md`` and
``docs/pre-v0-1-migration-policy.md`` in the repository.

Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
