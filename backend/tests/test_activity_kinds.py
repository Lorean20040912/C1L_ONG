"""Genurile de activitate: setul implicit pe forma organizatorică, Setări (CRUD), selecția pe document / rând,
legătura cu tipul activității din ONG17 și raportul pe genuri."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.activity_kinds.defaults import TEMPLATES, template_for
from app.activity_kinds.models import ActivityKind
from app.core.enums import DocumentType, EntityType
from app.documents.models import Document
from app.posting.engine import LineInput, PostingError, post_document
from app.posting.models import EntryLine
from tests.conftest import auth_headers, make_accounts, make_org, make_user


@pytest.fixture
def setup(db, client):
    user = make_user(db, "contabil@exemplu.md")
    org = make_org(db, user, "AO Alfa")
    acc = make_accounts(db, org, "242", "616", "716", "717")
    return client, auth_headers(user), user, org, acc


def url(org, tail=""):
    return f"/organizations/{org.id}/activity-kinds{tail}"


def new_doc(db, org, kind=None):
    doc = Document(organization_id=org.id, type=DocumentType.other, doc_number="A1", doc_date=date(2026, 11, 3),
                   activity_kind_id=kind)  # fmt: skip
    db.add(doc)
    db.flush()
    return doc


def test_setul_implicit_pe_forma_organizatorica():
    assert template_for(EntityType.ngo_association) == "ong"
    assert template_for(EntityType.other) == "ong"  # implicit: ONG
    assert template_for(EntityType.srl) == "srl" and template_for(EntityType.sa) == "srl"
    assert template_for(EntityType.gt) == "gt" and template_for(EntityType.ii) == "ii"
    ong = {code: rt for code, _n, rt, _d in TEMPLATES["ong"]}
    assert ong["PROIECTE"] == "special_purpose" and ong["ECONOMICA"] == "economic" and ong["STATUTARA"] == "other"
    for template in TEMPLATES.values():
        assert sum(1 for *_x, default in template if default) == 1


def test_lista_incarca_setul_ong_si_crud(setup):
    client, h, _u, org, _a = setup
    rows = client.get(url(org), headers=h).json()
    assert [r["code"] for r in rows][:3] == ["STATUTARA", "ECONOMICA", "PROIECTE"]
    assert sum(r["is_default"] for r in rows) == 1
    # adăugare; cod duplicat respins; tip de raport invalid respins
    new = {"code": "chirii", "name": "Venituri din chirii", "report_activity_type": "economic"}
    r = client.post(url(org), json=new, headers=h)
    assert r.status_code == 201 and r.json()["code"] == "CHIRII"
    assert client.post(url(org), json=new, headers=h).status_code == 422
    assert client.post(url(org), json={**new, "code": "X", "report_activity_type": "nu"}, headers=h).status_code == 422
    # un singur gen implicit
    r = client.put(url(org, f"/{r.json()['id']}"), json={**new, "code": "CHIRII", "is_default": True}, headers=h)
    assert r.status_code == 200
    assert sum(x["is_default"] for x in client.get(url(org), headers=h).json()) == 1
    # setul altei forme se adaugă fără să strice ce există
    rows = client.post(url(org, "/load-template"), json={"template": "institutie_publica"}, headers=h).json()
    assert "BUGETARA" in {x["code"] for x in rows} and "STATUTARA" in {x["code"] for x in rows}
    assert client.post(url(org, "/load-template"), json={"template": "nu"}, headers=h).status_code == 422


def test_set_srl_pentru_srl(db, client):
    user = make_user(db, "srl@exemplu.md")
    org = make_org(db, user, "SRL Beta")
    org.entity_type = EntityType.srl
    db.flush()
    codes = [r["code"] for r in client.get(url(org), headers=auth_headers(user)).json()]
    assert "COMERCIALA" in codes and "STATUTARA" not in codes


def test_genul_documentului_ajunge_pe_randuri_si_in_tipul_activitatii(db, setup):
    _c, _h, user, org, acc = setup
    kinds = {k.code: k for k in _ensure(db, org)}
    doc = new_doc(db, org, kinds["PROIECTE"].id)
    created = post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id, lines=[
        LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["616"].id, amount=Decimal(100)),
        LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["716"].id, amount=Decimal(40),
                  activity_kind_id=kinds["ECONOMICA"].id),
    ])  # fmt: skip
    assert created[0].activity_kind_id == kinds["PROIECTE"].id and created[0].activity_type == "special_purpose"
    assert created[1].activity_kind_id == kinds["ECONOMICA"].id and created[1].activity_type == "economic"


def test_gen_strain_organizatiei_respins(db, setup):
    _c, _h, user, org, acc = setup
    other = make_org(db, make_user(db, "alt@exemplu.md"), "AO Alta")
    foreign = _ensure(db, other)[0]
    doc = new_doc(db, org, foreign.id)
    with pytest.raises(PostingError):
        post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id, lines=[
            LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["616"].id, amount=Decimal(1))])  # fmt: skip


def test_gen_folosit_nu_se_sterge_si_raportul_pe_genuri(db, setup):
    client, h, user, org, acc = setup
    kinds = {k.code: k for k in _ensure(db, org)}
    doc = new_doc(db, org)
    assert client.put(f"/organizations/{org.id}/documents/{doc.id}/activity-kind",
                      json={"activity_kind_id": str(kinds["PROIECTE"].id)}, headers=h).status_code == 204  # fmt: skip
    db.refresh(doc)
    post_document(db, organization_id=org.id, document_id=doc.id, user_id=user.id, lines=[
        LineInput(debit_account_id=acc["242"].id, credit_account_id=acc["616"].id, amount=Decimal(500)),
        LineInput(debit_account_id=acc["717"].id, credit_account_id=acc["242"].id, amount=Decimal(120),
                  activity_kind_id=kinds["ECONOMICA"].id),
    ])  # fmt: skip
    assert client.delete(url(org, f"/{kinds['PROIECTE'].id}"), headers=h).status_code == 409
    # document înregistrat: genul nu se mai schimbă direct
    assert client.put(f"/organizations/{org.id}/documents/{doc.id}/activity-kind",
                      json={"activity_kind_id": None}, headers=h).status_code == 422  # fmt: skip
    rep = client.get(f"/organizations/{org.id}/reports/activity-kinds",
                     params={"date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h).json()  # fmt: skip
    by = {r["code"]: r for r in rep}
    assert Decimal(by["PROIECTE"]["income"]) == 500 and Decimal(by["ECONOMICA"]["expense"]) == 120
    assert Decimal(by["ECONOMICA"]["result"]) == -120


def test_gen_nefolosit_se_sterge(setup):
    client, h, _u, org, _a = setup
    rows = client.get(url(org), headers=h).json()
    assert client.delete(url(org, f"/{rows[-1]['id']}"), headers=h).status_code == 204


def _ensure(db, org):
    from app.activity_kinds.router import ensure_defaults

    ensure_defaults(db, org.id)
    return list(db.scalars(select(ActivityKind).where(ActivityKind.organization_id == org.id).order_by(ActivityKind.sort_order)))
