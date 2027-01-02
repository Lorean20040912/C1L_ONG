"""Profiluri de import corectate după extrasele reale (MAIB 0/1 și date cu an din 2 cifre; FinComBank XML ROWDATA).

Revision ID: bnk_0002
Revises: mrg_0015
Create Date: 2026-12-05
"""

import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "bnk_0002"
down_revision = "mrg_0015"
branch_labels = None
depends_on = None

_FIN = {
    "parser": "xml_rowdata", "row_tag": "ROW", "amount_divisor": 100, "date_formats": ["%y%m%d"],
    "fields": {"dc": "OPERATIONTYPE", "date": "POSTINGDATE", "amount": "AMOUNT", "account": "IBAN_A", "currency": "CURRENCYID",
               "doc_number": "DOCUMENTNO", "tx_code": "TRANSACTIONCODE", "purpose": "DETAILSOFPAYMENT", "counterparty_iban": "IBAN_B",
               "counterparty_idno": "CORRFISCALCODE", "counterparty_name": "CORRSNAME"},
    "direction": {"field": "dc", "incoming": ["1"], "outgoing": ["0"]},
}


_MAIB_TXT = {  # antetul fișierului nu are coloana CCORT, deci coloanele se iau după poziție; rândul 2 = soldul inițial
    "parser": "delimited", "separator": "^", "header": False, "skip_rows": 2, "date_formats": ["%m/%d/%y", "%d.%m.%Y", "%Y%m%d"],
    "fields": {"date": 0, "doc_number": 1, "dc": 2, "account": 4, "counterparty_iban": 5, "counterparty_idno": 8, "counterparty_name": [10, 11],
               "currency": 12, "amount": 13, "purpose": [16, 17, 18, 19], "tx_code": 24},
    "direction": {"field": "dc", "incoming": ["C", "K", "1"], "outgoing": ["D", "0"]},
}
_MOLDIN_XML = {
    "parser": "xml_rowdata", "row_tag": "ROW", "direction": {"mode": "by_account"}, "date_formats": ["%d.%m.%Y", "%y%m%d", "%Y-%m-%d"],
    "fields": {"date": "DOCUMENTDATE", "amount": "AMOUNT", "purpose": "GROUND", "tx_code": "TRANSACTIONCODE", "doc_number": "DOCUMENTNUMBER",
               "payer_account": "PAYERACCOUNT", "payer_idno": "PAYERFCODE", "payer_name": "PAYER",
               "receiver_account": "RECEIVERACCOUNT", "receiver_idno": "RECEIVERFCODE", "receiver_name": "RECEIVER"},
}


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE bank_formats SET layout = CAST(:l AS jsonb) WHERE organization_id IS NULL AND bank_name='MAIB' AND direction='import_statement' AND file_type='txt'"), {"l": json.dumps(_MAIB_TXT)})
    bind.execute(sa.text("UPDATE bank_formats SET layout = CAST(:l AS jsonb) WHERE organization_id IS NULL AND bank_name='Moldindconbank' AND direction='import_statement' AND file_type='xml'"), {"l": json.dumps(_MOLDIN_XML)})
    # MAIB: DC = 0 (debit) / 1 (credit); numele contrapărții = DENC + DENCT; TXT are data lună/zi/an (mm/dd/yy)
    for ft, formats in (("csv", ["%d-%m-%Y", "%d.%m.%Y"]), ("dbf", ["%Y%m%d", "%d.%m.%Y"])):
        row = bind.execute(sa.text("SELECT id, layout FROM bank_formats WHERE organization_id IS NULL AND bank_name='MAIB' AND direction='import_statement' AND file_type=:ft"), {"ft": ft}).first()
        if row:
            lay = dict(row[1])
            lay["date_formats"] = formats
            lay["fields"] = {**lay.get("fields", {}), "counterparty_name": ["DENC", "DENCT"]}
            lay["direction"] = {"field": "dc", "incoming": ["C", "K", "1"], "outgoing": ["D", "0"]}
            bind.execute(sa.text("UPDATE bank_formats SET layout = CAST(:l AS jsonb) WHERE id = :id"), {"l": json.dumps(lay), "id": row[0]})
    bind.execute(sa.text(
        "INSERT INTO bank_formats (id, organization_id, bank_name, file_type, direction, encoding, layout, version) "
        "VALUES (:id, NULL, 'FinComBank', 'xml', 'import_statement', 'utf-8', CAST(:layout AS jsonb), 1)"),
        {"id": str(uuid.uuid4()), "layout": json.dumps(_FIN)})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM bank_formats WHERE organization_id IS NULL AND bank_name='FinComBank' AND direction='import_statement' AND file_type='xml'"))
