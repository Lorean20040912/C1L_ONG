"""Catalogul grupelor de mijloace fixe (al entității) și durata fiscală pe fișă."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "mfc_0001"
down_revision = "man_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fa_catalog_groups",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("code", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("life_min_years", sa.Numeric(5, 1)),
        sa.Column("life_max_years", sa.Numeric(5, 1)),
        sa.Column("note", sa.Text),
        sa.UniqueConstraint("organization_id", "code", name="uq_fa_catalog_groups_code"),
    )
    op.add_column("fixed_assets", sa.Column("tax_useful_life_months", sa.Integer))


def downgrade() -> None:
    op.drop_column("fixed_assets", "tax_useful_life_months")
    op.drop_table("fa_catalog_groups")
