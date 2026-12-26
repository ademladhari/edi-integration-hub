"""Runs migrations on the connection that hub_common.migrate opened."""

from alembic import context

from hub_common.models import Base

connection = context.config.attributes["connection"]
context.configure(connection=connection, target_metadata=Base.metadata, compare_server_default=True)
with context.begin_transaction():
    context.run_migrations()
