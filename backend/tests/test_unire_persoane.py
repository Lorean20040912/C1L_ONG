"""Persoanele dublate de importurile vechi din 1C (aceeași persoană de două ori în 1C) se unesc într-una."""

from sqlalchemy import select

from app.onec_import.infobase_import import _merge_person, _same_person
from app.payroll.models import Contract, Person
from tests.test_payroll import contract, ong, person  # noqa: F401


def test_unirea_persoanelor_cu_acelasi_idnp(db, ong):  # noqa: F811
    _, org, _, g, bl, _ = ong
    keep = person(db, org, "Popescu Ion", "2099000000011")
    drop = person(db, org, "POPESCU ION", "2099000000011", cpas=None)
    contract(db, drop, funding=[(g["sor"], bl["sal"], 100)])
    assert (
        _same_person(db, org.id, "Popescu Ion", "2099000000011", exclude=drop.id).id
        == keep.id
    )
    keep_id, drop_id = keep.id, drop.id
    assert _merge_person(db, drop=drop_id, keep=keep_id)
    assert db.get(Person, drop_id) is None
    assert (
        db.scalar(select(Contract.person_id).where(Contract.person_id == keep_id))
        == keep_id
    )
    # aceeași persoană nu se unește cu ea însăși
    assert not _merge_person(db, drop=keep_id, keep=keep_id)


def test_dupa_nume_doar_cand_una_nu_are_idnp(db, ong):  # noqa: F811
    _, org, _, _, _, _ = ong
    a = person(db, org, "Rusu Ana", "2099000000022")
    assert _same_person(db, org.id, "Rusu  Ana", "").id == a.id
    assert (
        _same_person(db, org.id, "Rusu Ana", "2099000000033") is None
    )  # IDNP diferit: altă persoană
