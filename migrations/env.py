"""Use only the database connection supplied by the CCE application.

CCE 애플리케이션에서 제공한 DB 연결만 사용한다."""

from alembic import context

from CCE.models import db

context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=db.metadata,
    render_as_batch=True,
)
with context.begin_transaction():
    context.run_migrations()
