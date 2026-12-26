"""Clientul API al SIA „e-Factura” (SFS), varianta semiautomatizată.

Din ghidul SFS: serviciu WCF (SOAP 1.1, basicHttpBinding, securitate TransportWithMessageCredential) — HTTPS și
utilizatorul API + parola în antetul WS-Security (UsernameToken, cu Timestamp) la fiecare apel. Adresa
serviciului: https://efactura-api.sfs.md/Service.svc, contractul `IService` (http://tempuri.org/), datele în
spațiul `AX.EFactura.Model.ApiModel`; câmpurile în ordinea din WSDL, cu RequestId primul. Utilizatorul API îl creează
directorul în e-Factura: Setări → Utilizatorii companiei → „Creează un utilizator API”.
Semnarea, anularea și respingerea se fac apoi manual, în interfața web e-Factura (metoda semiautomatizată).

Spațiile de nume ale contractului (implicit WCF: http://tempuri.org/) se pot schimba din configurare dacă WSDL-ul
serviciului le declară altfel; răspunsurile se citesc după numele local al elementelor, fără spații de nume.
"""

import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape

import httpx

PROD_URL = "https://efactura-api.sfs.md/Service.svc"
TEST_URL = PROD_URL  # nume vechi; SFS nu publică altă adresă API
# adresele puse înainte în program, care nu există în DNS
OLD_URLS = ("https://api-test.fisc.md/Service.svc", "https://api.fisc.md/Service.svc")
SERVICE_NS = "http://tempuri.org/"
CONTRACT = "IService"
DATA_NS = "http://schemas.datacontract.org/2004/07/AX.EFactura.Model.ApiModel"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
PWD_TEXT = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText"

ROLE_SUPPLIER, ROLE_BUYER = 1, 2
INVOICE_STATUS = {0: "Draft", 1: "Semnat de furnizor", 2: "Refuzat de cumpărător", 3: "Acceptat de cumpărător",
                  5: "Anulat de furnizor", 6: "Arhivat", 7: "Trimis la cumpărător", 8: "Semnat de cumpărător",
                  10: "Transportat"}  # fmt: skip


# statutele căutate (ghidul SFS, SearchParameters.InvoiceStatus); 0 = Draft nu se caută
SEARCH_STATUSES = (7, 1, 8, 3, 2, 10, 5, 6, 9, 11)


class EfacturaApiError(RuntimeError):
    pass


@dataclass
class RemoteInvoice:
    seria: str
    number: str
    status: int | None
    xml: str | None = None
    message: str | None = None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_all(node: ET.Element, name: str) -> list[ET.Element]:
    return [e for e in node.iter() if _local(e.tag) == name]


def _text(node: ET.Element, name: str) -> str | None:
    e = next((c for c in node if _local(c.tag) == name), None)
    return e.text.strip() if e is not None and e.text else None


def _value(name: str, value) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        inner = "".join(_value(k, v) for k, v in value.items())
        return f"<d:{name}>{inner}</d:{name}>"
    if isinstance(value, list):
        inner = "".join(_value(item[0], item[1]) for item in value)
        return f"<d:{name}>{inner}</d:{name}>"
    if isinstance(value, (datetime, date)):
        value = value.isoformat() if isinstance(value, datetime) else f"{value.isoformat()}T00:00:00"
    return f"<d:{name}>{escape(str(value))}</d:{name}>"


class EfacturaClient:
    def __init__(self, username: str, password: str, url: str = TEST_URL, *, service_ns: str = SERVICE_NS,
                 data_ns: str = DATA_NS, http: httpx.Client | None = None, timeout: float = 60):  # fmt: skip
        if not username or not password:
            raise EfacturaApiError("Lipsește utilizatorul API e-Factura sau parola")
        self.username, self.password = username, password
        self.url = PROD_URL if url in OLD_URLS else url
        self.service_ns, self.data_ns = service_ns, data_ns
        self.http = http or httpx.Client(timeout=timeout)
        self.last: dict | None = None  # ultimul schimb (fără parolă), pentru diagnostic când lista vine goală
        self.attempts: list[dict] = []  # căutările făcute: statut, câte facturi, eroare
        self.incomplete = False

    def envelope(self, op: str, request: dict) -> str:
        body = "".join(_value(k, v) for k, v in request.items())
        now = datetime.now(timezone.utc).replace(microsecond=0)
        created, expires = now.strftime("%Y-%m-%dT%H:%M:%SZ"), (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
            f'<s:Header><o:Security xmlns:o="{WSSE}" xmlns:u="{WSU}">'
            f'<u:Timestamp u:Id="TS"><u:Created>{created}</u:Created><u:Expires>{expires}</u:Expires></u:Timestamp>'
            '<o:UsernameToken u:Id="UsernameToken">'
            f"<o:Username>{escape(self.username)}</o:Username>"
            f'<o:Password Type="{PWD_TEXT}">{escape(self.password)}</o:Password>'
            "</o:UsernameToken></o:Security></s:Header>"
            f'<s:Body><{op} xmlns="{self.service_ns}"><request xmlns:d="{self.data_ns}">{body}</request></{op}>'
            "</s:Body></s:Envelope>"
        )

    def call(self, op: str, request: dict) -> ET.Element:
        headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{self.service_ns}{CONTRACT}/{op}"'}
        envelope = self.envelope(op, request)
        try:
            r = self.http.post(self.url, content=envelope.encode(), headers=headers)
        except httpx.HTTPError as exc:
            raise EfacturaApiError(f"SIA e-Factura nu răspunde ({self.url}): {exc}") from None
        safe = envelope.replace(escape(self.password), "***").replace(escape(self.username), "<utilizator>")
        body = safe.split("<s:Body>", 1)[-1].split("</s:Body>", 1)[0]
        self.last = {"operation": op, "url": self.url, "http_status": r.status_code, "request": body,
                     "response": r.text[:20000]}  # fmt: skip
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise EfacturaApiError(f"Răspuns neașteptat de la e-Factura (HTTP {r.status_code})") from None
        fault = next(iter(_find_all(root, "Fault")), None)
        if fault is not None:
            msg = next((e.text for e in fault.iter() if _local(e.tag) in ("faultstring", "Text") and e.text), "eroare")
            if "Authentication" in msg or "Authorization" in msg:
                msg = "Autentificarea în e-Factura a eșuat: verificați utilizatorul API și parola"
            raise EfacturaApiError(msg)
        result = next(iter(_find_all(root, f"{op}Result")), None)
        if result is None:
            raise EfacturaApiError(f"Răspunsul e-Factura nu conține {op}Result (HTTP {r.status_code})")
        status = _text(result, "Status")
        if status is not None and status != "2":  # 2 = executat cu succes
            raise EfacturaApiError(_text(result, "ErrorMessage") or _text(result, "Message") or "Eroare la executare în e-Factura")
        return result

    @staticmethod
    def _invoices(result: ET.Element) -> list[RemoteInvoice]:
        out = []
        for node in _find_all(result, "Results"):
            for inv in node:
                st = _text(inv, "InvoiceStatus")
                out.append(RemoteInvoice(seria=_text(inv, "Seria") or "", number=_text(inv, "Number") or "",
                                         status=int(st) if st and st.isdigit() else None, xml=_text(inv, "Xml") or _text(inv, "XML"),
                                         message=_text(inv, "Message")))  # fmt: skip
        return out

    def search(self, *, role: int, date_from: date, date_to: date, status: int | None = None) -> list[RemoteInvoice]:
        """Fără statut: câte o căutare pe fiecare statut (în SIA, statutul lipsă înseamnă 0 = Draft → listă goală),
        plus „Semnat de furnizor” fără dată (căutarea după dată le scapă uneori). Fiecare încercare rămâne în `attempts`;
        o eroare la un statut nu pierde ce s-a găsit la celelalte (`incomplete`). Toate cu eroare → eroarea se ridică."""
        if status is not None:
            return self._search_one(role, date_from, date_to, status, dated=True)
        self.attempts: list[dict] = []
        seen: dict[tuple[str, str], RemoteInvoice] = {}
        first_ok = None
        first_err: EfacturaApiError | None = None
        for st, dated in [(st, True) for st in SEARCH_STATUSES] + [(1, False)]:
            try:
                found = self._search_one(role, date_from, date_to, st, dated=dated)
            except EfacturaApiError as exc:
                first_err = first_err or exc
                self.attempts.append({"status": st, "dated": dated, "count": 0, "error": str(exc)[:300]})
                continue
            first_ok = first_ok or self.last
            self.attempts.append({"status": st, "dated": dated, "count": len(found), "error": None})
            for inv in found:
                if inv.status is None:
                    inv.status = st
                seen.setdefault((inv.seria, inv.number), inv)
        if first_ok is None and first_err is not None:
            raise first_err
        self.incomplete = any(a["error"] for a in self.attempts)
        if first_ok is not None:
            self.last = first_ok
        return list(seen.values())

    def _search_one(self, role: int, date_from: date, date_to: date, status: int, *, dated: bool) -> list[RemoteInvoice]:
        params: dict = {"InvoiceStatus": status}
        if dated:
            params["IssuedOn"] = {"EndDate": datetime.combine(date_to, datetime.max.time().replace(microsecond=0)),
                                  "StartDate": datetime.combine(date_from, datetime.min.time())}  # fmt: skip
        result = self.call("SearchInvoices", {"RequestId": str(uuid.uuid4()), "ActorRole": role, "Parameters": params})
        return self._invoices(result)

    def xml_by_seria_number(self, items: list[tuple[str, str]]) -> list[RemoteInvoice]:
        ids = [("InvoiceIndentificator", {"Number": n, "Seria": s}) for s, n in items]
        result = self.call("GetInvoicesBySeriaNumber", {"RequestId": str(uuid.uuid4()), "SeriaAndNumbers": ids})
        return self._invoices(result)

    def post_invoices(self, xml: str, *, signed: bool = False) -> dict:
        result = self.call("PostInvoices", {"RequestId": str(uuid.uuid4()), "ActorRole": ROLE_SUPPLIER, "InvoicesXml": xml,
                                            "InvoicesXmlStatus": "1" if signed else "0"})  # fmt: skip
        return {"total": int(_text(result, "TotalInvoices") or 0), "posted": int(_text(result, "TotalInvoicesPosted") or 0),
                "error": _text(result, "ErrorMessage")}  # fmt: skip

    def _results(self, op: str, request: dict) -> list[dict]:
        result = self.call(op, request)
        out = []
        for node in _find_all(result, "Results"):
            for inv in node:
                out.append({"seria": _text(inv, "Seria") or "", "number": _text(inv, "Number") or "",
                            "ok": (_text(inv, "Status") or "2") == "2", "message": _text(inv, "Message")})  # fmt: skip
        return out

    def accept(self, items: list[tuple[str, str]]) -> list[dict]:
        """Cumpărătorul acceptă facturile (PostAcceptedInvoices); semnarea rămâne în portal."""
        ids = [("InvoiceIndentificator", {"Number": n, "Seria": s}) for s, n in items]
        return self._results("PostAcceptedInvoices", {"RequestId": str(uuid.uuid4()), "SeriaAndNumbers": ids})

    def reject(self, items: list[tuple[str, str]], comment: str) -> list[dict]:
        """Cumpărătorul refuză facturile, cu motivul (PostRejectedInvoices)."""
        ids = [("InvoiceComment", {"Comment": comment, "Number": n, "Seria": s}) for s, n in items]
        return self._results("PostRejectedInvoices", {"RequestId": str(uuid.uuid4()), "InvoicesComments": ids})

    def cancel(self, items: list[tuple[str, str]], comment: str) -> list[dict]:
        """Furnizorul anulează facturile emise, cu motivul (PostCanceledInvoices)."""
        ids = [("InvoiceComment", {"Comment": comment, "Number": n, "Seria": s}) for s, n in items]
        return self._results("PostCanceledInvoices", {"RequestId": str(uuid.uuid4()), "InvoicesComments": ids})

    def statuses(self, items: list[tuple[str, str]]) -> list[RemoteInvoice]:
        ids = [("InvoiceIndentificator", {"Number": n, "Seria": s}) for s, n in items]
        result = self.call("CheckInvoicesStatus", {"RequestId": str(uuid.uuid4()), "SeriaAndNumbers": ids})
        return self._invoices(result)
