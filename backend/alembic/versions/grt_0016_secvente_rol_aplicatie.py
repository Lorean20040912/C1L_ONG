"""Rolul aplicației poate repune secvențele (setval) după restabilirea unei copii.

Fără UPDATE pe secvențe, „Restabilire din fișier” cădea cu „permission denied for sequence”.

Revision ID: grt_0016
Revises: grt_0015
Create Date: 2027-01-02
"""

import re

from alembic import op

from app.core.config import get_settings

revision = "grt_0016"
down_revision = "grt_0015"
branch_labels = None
depends_on = None


def _user() -> str | None:
    user = get_settings().app_db_user
    if not user or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", user):
        return None
    exists = op.get_bind().exec_driver_sql(f"select 1 from pg_roles where rolname = '{user}'").scalar()
    return user if exists else None


def upgrade() -> None:
    user = _user()
    if user:
        op.execute(f'GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO "{user}"')
        op.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO "{user}"')


def downgrade() -> None:
    user = _user()
    if user:
        op.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE UPDATE ON SEQUENCES FROM "{user}"')
        op.execute(f'REVOKE UPDATE ON ALL SEQUENCES IN SCHEMA public FROM "{user}"')
