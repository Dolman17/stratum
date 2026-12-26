from alembic import context
from sqlalchemy import create_engine
from stratum import models
from stratum.config import get_settings

target_metadata = models.Base.metadata


def run(connection=None, url=None):
    context.configure(
        connection=connection, url=url, target_metadata=target_metadata, compare_type=True, transaction_per_migration=True
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run(url=get_settings().sqlalchemy_url)
elif context.config.attributes.get("connection") is not None:
    run(connection=context.config.attributes["connection"])
else:
    with create_engine(get_settings().sqlalchemy_url).connect() as conn:
        run(connection=conn)
