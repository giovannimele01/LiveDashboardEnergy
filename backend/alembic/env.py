"""Alembic environment.

The same migrations are applied to every data schema (`public` for real data, `demo` for
synthetic data), each with its own `alembic_version` table. Migrations use unqualified
table names, resolved through the search_path set below.
"""

from logging.config import fileConfig

from sqlalchemy import Connection, create_engine, text

from alembic import context
from app.core.config import get_settings
from app.core.modes import DATA_SCHEMAS
from app.db.migration_utils import SCHEMA_ATTRIBUTE
from app.db.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _quote(connection: Connection, schema: str) -> str:
    return connection.dialect.identifier_preparer.quote_schema(schema)


def run_migrations_offline() -> None:
    for schema in DATA_SCHEMAS:
        config.attributes[SCHEMA_ATTRIBUTE] = schema
        context.configure(
            url=get_settings().database_url,
            target_metadata=target_metadata,
            literal_binds=True,
            version_table_schema=schema,
        )
        with context.begin_transaction():
            context.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            context.execute(f"SET search_path TO {schema}")
            context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(get_settings().database_url)
    for schema in DATA_SCHEMAS:
        config.attributes[SCHEMA_ATTRIBUTE] = schema
        with engine.connect() as connection:
            quoted = _quote(connection, schema)  # schema names are constants, not user input
            connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {quoted}"))
            connection.execute(text(f"SET search_path TO {quoted}"))
            connection.commit()
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                version_table_schema=schema,
            )
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
