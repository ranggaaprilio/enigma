"""The migrated schema holds nothing the models do not map.

A cut feature leaves its tables and columns behind until a contract migration drops them
(AGENTS.md gotcha 25). This test is what says that step is still owed: it fails while the
database at ``head`` carries a table or column with no model.
"""

from sqlalchemy import text

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.db.base import Base
from tests.run_fixtures import db_session

__all__ = ["db_session"]

# Owned by Alembic, not by a model.
UNMAPPED_TABLES = {"alembic_version"}


async def test_schema_has_no_table_or_column_without_a_model(db_session):
    session, _ = db_session
    rows = await session.execute(
        text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public'"
        )
    )
    in_database: dict[str, set[str]] = {}
    for table, column in rows:
        in_database.setdefault(table, set()).add(column)

    mapped = {
        table.name: {column.name for column in table.columns}
        for table in Base.metadata.tables.values()
    }

    orphan_tables = sorted(set(in_database) - set(mapped) - UNMAPPED_TABLES)
    orphan_columns = sorted(
        f"{table}.{column}"
        for table, columns in in_database.items()
        if table in mapped
        for column in columns - mapped[table]
    )
    missing = sorted(
        f"{table}.{column}"
        for table, columns in mapped.items()
        for column in columns - in_database.get(table, set())
    )

    assert orphan_tables == []
    assert orphan_columns == []
    assert missing == []
