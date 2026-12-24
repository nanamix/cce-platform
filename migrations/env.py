"""Use only the database connection supplied by the CCE application."""

from alembic import context

from CCE.models import db

context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=db.metadata,
    render_as_batch=True,
)
with context.begin_transaction():
    context.run_migrations()
