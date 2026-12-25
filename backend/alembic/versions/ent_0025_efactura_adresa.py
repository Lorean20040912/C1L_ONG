"""Adresa API e-Factura: efactura-api.sfs.md (adresele api-test.fisc.md / api.fisc.md nu există în DNS)."""

from alembic import op

revision = "ent_0025"
down_revision = "ent_0024"
branch_labels = None
depends_on = None

NEW = "https://efactura-api.sfs.md/Service.svc"
OLD = ("https://api-test.fisc.md/Service.svc", "https://api.fisc.md/Service.svc")


def upgrade() -> None:
    op.execute(f"ALTER TABLE efactura_api_settings ALTER COLUMN url SET DEFAULT '{NEW}'")
    op.execute(f"UPDATE efactura_api_settings SET url = '{NEW}' WHERE url IN {OLD}")


def downgrade() -> None:
    op.execute(f"ALTER TABLE efactura_api_settings ALTER COLUMN url SET DEFAULT '{OLD[0]}'")
