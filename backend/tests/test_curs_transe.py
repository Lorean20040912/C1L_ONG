"""Cursul tranșelor: fiecare tranșă are cursul ei; suma în lei și cursul nu se contrazic (ultimul scris câștigă); rapoartele în
lucru se recalculează singure, cele trimise rămân cum au fost; tranșa aleasă de mână pe o plată (cursul o urmează) și cursul
scris de mână (rămâne). Date inventate."""

from tests.test_payroll import ong  # noqa: F401
from tests.test_payroll_api import api, base  # noqa: F401
from tests.test_rapoarte_depuse import _budget


def _rows(v):
    return sorted(((x["description"], x["amount_mdl"], x["tranche_no"], x["rate"]) for x in v["rows"] if not x["excluded"]))


def test_cursul_transelor_si_recalcularea(api, db):  # noqa: F811
    client, h, org, *_ = api
    url = f"{base(org)}/donor"
    gid = _budget(client, h, url)  # tranșele: 100 EUR și 1000 EUR, ambele la 20
    tr = client.get(f"{url}/grants", headers=h).json()
    tr = next(g for g in tr if g["id"] == gid)["tranches"]
    t1, t2 = tr[0]["id"], tr[1]["id"]
    assert [x["amount_mdl"] for x in tr] == ["2000.00", "20000.00"] and tr[0]["source"] == "scris"
    rep = client.post(f"{url}/grants/{gid}/reports", json={"period_start": "2026-02-01", "period_end": "2026-04-30"}, headers=h).json()
    rid = rep["report"]["id"]
    by = {s["code"]: s["id"] for s in rep["summary"]}
    for day, amount, desc in (("2026-02-10", "1500", "A"), ("2026-02-20", "1000", "B")):
        client.post(f"{url}/reports/{rid}/rows", json={"budget_line_id": by["7.1.1"], "pay_date": day, "description": desc, "amount_mdl": amount},
                    headers=h)  # fmt: skip
    v = client.post(f"{url}/reports/{rid}/regenerate", headers=h).json()
    assert ("A", "1500.00", 1, "20.0000") in _rows(v) and any(r[0] == "B" and r[2] == 1 for r in _rows(v))

    # cursul tranșei 1 → 25: întâi doar ce s-ar schimba (nimic salvat), apoi de-adevăratelea
    dry = client.put(f"{url}/tranches/{t1}?dry_run=true", json={"exchange_rate": "25"}, headers=h).json()
    assert dry["tranches"][0]["amount_mdl"] == "2500.00" and dry["effect"] == [{"number": 1, "locked": False, "rows": 2, "status": "draft"}]
    assert client.get(f"{url}/reports/{rid}", headers=h).json()["tranches"][0]["rate"] == "20.0000"
    r = client.put(f"{url}/tranches/{t1}", json={"exchange_rate": "25"}, headers=h).json()
    assert r["effect"][0]["rows"] == 2
    v = client.get(f"{url}/reports/{rid}", headers=h).json()
    assert all(x[3] == "25.0000" for x in _rows(v))  # și rândul adăugat de mână (editat) urmează cursul nou
    # suma în lei din extras → cursul se calculează din ea
    r = client.put(f"{url}/tranches/{t1}", json={"amount_mdl": "2050"}, headers=h).json()
    assert r["tranches"][0]["rate"] == "20.5000"
    v = client.get(f"{url}/reports/{rid}", headers=h).json()
    rows = {x["description"]: x for x in v["rows"] if not x["excluded"]}
    assert rows["A"]["rate"] == "20.5000"
    assert "550.00" in rows["B"]["flags"][0]["msg"]  # plata scrisă de mână nu se taie: se spune cât a rămas din tranșa 1

    # tranșa aleasă de mână: cursul o urmează și când i se schimbă cursul; cursul scris de mână rămâne
    client.patch(f"{url}/rows", json={"ids": [rows["A"]["id"]], "changes": {"tranche_no": 2}}, headers=h)
    b_ids = [x["id"] for x in v["rows"] if x["description"] == "B" and not x["excluded"]]
    client.patch(f"{url}/rows", json={"ids": b_ids[:1], "changes": {"rate": "19.5"}}, headers=h)
    client.put(f"{url}/tranches/{t2}", json={"exchange_rate": "21"}, headers=h)
    v = client.get(f"{url}/reports/{rid}", headers=h).json()
    rows = {x["id"]: x for x in v["rows"]}
    row_a = next(x for x in v["rows"] if x["description"] == "A")
    assert row_a["rate"] == "21.0000" and row_a["rate_mode"] == "tranche" and row_a["tranche_no"] == 2
    assert rows[b_ids[0]]["rate"] == "19.5000" and rows[b_ids[0]]["rate_mode"] == "rate"
    assert v["tranches"][1]["used_mdl"] != "0.00"

    # raportul trimis nu se mai schimbă singur; se spune că folosește tranșa
    client.patch(f"{url}/reports/{rid}", json={"status": "sent"}, headers=h)
    before = _rows(client.get(f"{url}/reports/{rid}", headers=h).json())
    r = client.put(f"{url}/tranches/{t2}", json={"exchange_rate": "22"}, headers=h).json()
    assert r["effect"] and r["effect"][0]["locked"] and r["effect"][0]["number"] == 1
    assert _rows(client.get(f"{url}/reports/{rid}", headers=h).json()) == before
    # tranșa nouă cere suma; cursul BNM e doar o sugestie
    assert client.post(f"{url}/grants/{gid}/tranches", json={}, headers=h).status_code == 422
    assert client.get(f"{url}/grants/{gid}/tranches/bnm?on=2026-03-01", headers=h).status_code == 200
