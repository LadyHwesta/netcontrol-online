"""
migrate.py's one-time move of a single-tenant instance into a "default" org.

The suite runs on SQLite and migrate.py is PostgreSQL-only, so these check the
statements themselves. What they do was verified against a real PostgreSQL.
"""

import re

from migrate import MIGRATIONS
from models import Organization

STEPS = dict(MIGRATIONS)
MOVE = STEPS["multi-tenancy: move a single-tenant instance into a default org"]


def test_default_org_insert_covers_every_required_column():
    """create_all() gives these columns no database default, so leaving one
    out makes the first deploy of a new instance fail."""
    inserted = {c.strip() for c in re.search(
        r"INSERT INTO organizations \(([^)]*)\)", MOVE).group(1).split(",")}
    required = {c.name for c in Organization.__table__.columns
                if not c.nullable and not c.primary_key and c.server_default is None}
    assert required <= inserted


def test_members_are_only_moved_when_the_default_org_is_created():
    """migrate.py runs on every deploy. Adding members in a step of its own
    put every other org's users into "default", already approved."""
    assert "NOT EXISTS (SELECT 1 FROM organizations)" in MOVE
    adding = [name for name, sql in MIGRATIONS
              if "INSERT INTO organization_memberships" in sql and "'default'" in sql]
    assert adding == ["multi-tenancy: move a single-tenant instance into a default org"]
