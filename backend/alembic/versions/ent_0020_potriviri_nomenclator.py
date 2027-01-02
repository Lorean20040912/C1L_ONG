"""Potrivirile confirmate denumire de pe factura furnizorului → bunul din nomenclator (cu factorul de ambalaj).

Revision ID: ent_0020
Revises: ent_0019
Create Date: 2026-12-22 20:42:55.988223
"""

import sqlalchemy as sa
from alembic import op

from app.core.rls import disable_rls_sql, enable_rls_sql


revision = "ent_0020"
down_revision = "ent_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('item_match_rules',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('counterparty_key', sa.String(length=40), nullable=False),
    sa.Column('source_key', sa.String(length=300), nullable=False),
    sa.Column('stock_item_id', sa.UUID(), nullable=False),
    sa.Column('factor', sa.Numeric(precision=14, scale=4), server_default=sa.text('1'), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['stock_item_id'], ['stock_items.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('organization_id', 'counterparty_key', 'source_key', name='uq_item_match_rules')
    )
    for stmt in enable_rls_sql("item_match_rules"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in disable_rls_sql("item_match_rules"):
        op.execute(stmt)
    op.drop_table('item_match_rules')
