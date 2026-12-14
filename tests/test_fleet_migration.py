from alembic.config import Config
from alembic.script import ScriptDirectory


def test_fleet_migration_single_head():
    scripts = ScriptDirectory.from_config(Config("portal_alembic.ini"))
    assert scripts.get_heads() == ["20261214_portal_24"]
