"""Versioned convention data shared by the plan and Effects API tests."""


def insert_convention_version_two(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO analysis_convention_versions (version, document, document_digest, reason, actor_name)
            SELECT 2, document, document_digest, 'Reviewed again', 'Reviewer'
            FROM analysis_convention_versions WHERE version = 1
        """)
