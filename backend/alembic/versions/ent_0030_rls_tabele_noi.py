"""RLS pe tabelele noi: grupele catalogului MF (pe organizație) și mementoul „salariul meu” (pe organizație și,
în plus, doar rândurile utilizatorului curent când contextul îl fixează).

Revision ID: ent_0030
Revises: ent_0029
"""

from alembic import op
from app.core.rls import ORG_CONDITION, disable_rls_sql, enable_rls_sql

revision = "ent_0030"
down_revision = "ent_0029"
branch_labels = None
depends_on = None

_USER = "nullif(current_setting('app.user_id', true), '')"
PERSONAL = ("personal_salary_watch", "personal_salary_marks")


def upgrade() -> None:
    for stmt in enable_rls_sql("fa_catalog_groups"):
        op.execute(stmt)
    cond = f"({ORG_CONDITION}) AND ({_USER} IS NULL OR user_id = {_USER}::uuid)"
    for t in PERSONAL:
        op.execute(f'ALTER TABLE "{t}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS org_isolation ON "{t}"')
        op.execute(f'CREATE POLICY org_isolation ON "{t}" USING ({cond}) WITH CHECK ({cond})')


def downgrade() -> None:
    for t in ("fa_catalog_groups", *PERSONAL):
        for stmt in disable_rls_sql(t):
            op.execute(stmt)
