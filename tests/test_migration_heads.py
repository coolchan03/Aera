"""The setup and reporting drafts must remain one upgradeable migration chain."""

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_setup_and_reporting_migrations_have_one_head():
    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    script = ScriptDirectory.from_config(config)

    assert script.get_heads() == ["b8d1e5a2c640"]

