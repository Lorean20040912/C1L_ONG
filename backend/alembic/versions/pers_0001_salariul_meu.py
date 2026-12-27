"""Mementoul personal „salariul meu: luat / neluat” (al utilizatorului)."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "pers_0001"
down_revision = "mfc_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "personal_salary_watch",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(15, 2)),
        sa.Column("pay_day", sa.Integer),
        sa.Column("active", sa.Boolean, server_default=sa.text("true"), nullable=False),
        sa.UniqueConstraint(
            "user_id", "organization_id", name="uq_personal_salary_watch"
        ),
    )
    op.create_table(
        "personal_salary_marks",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("year", sa.Integer, nullable=False),
        sa.Column("month", sa.Integer, nullable=False),
        sa.Column("taken", sa.Boolean, server_default=sa.text("true"), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2)),
        sa.Column("taken_on", sa.Date),
        sa.Column("note", sa.String),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")
        ),
        sa.UniqueConstraint(
            "user_id",
            "organization_id",
            "year",
            "month",
            name="uq_personal_salary_mark",
        ),
    )


def downgrade() -> None:
    op.drop_table("personal_salary_marks")
    op.drop_table("personal_salary_watch")
