"""Create tables and add Phase 2 columns to an existing local SQLite database."""

from sqlalchemy import Engine

from app.db.base import Base

# SQLite's CREATE TABLE IF NOT EXISTS does not add columns to an existing table.
# These small additive migrations keep databases created during Phase 1 usable.
SQLITE_COLUMNS = {
    "incidents": {
        "scenario": "VARCHAR(40) NOT NULL DEFAULT 'unknown'",
        "diagnosis": "JSON",
    },
    "audit_entries": {
        "incident_id": "VARCHAR(36)",
        "event_data": "JSON NOT NULL DEFAULT '{}'",
    },
}


def initialize_database(engine: Engine) -> None:
    """Create missing tables and safely add the simulator's new SQLite columns."""
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name != "sqlite":
        return

    with engine.begin() as connection:
        for table_name, columns in SQLITE_COLUMNS.items():
            present = {
                row[1]
                for row in connection.exec_driver_sql(f"PRAGMA table_info({table_name})")
            }
            for column_name, definition in columns.items():
                if column_name not in present:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
                    )
