from alembic.config import Config
from alembic.script import ScriptDirectory


def test_fleet_migration_single_head():
    scripts = ScriptDirectory.from_config(Config("portal_alembic.ini"))
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert "20261214_portal_24" in {step.revision for step in scripts.iterate_revisions(heads[0], "base")}
