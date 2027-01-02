"""Google Drive (API v3) prin HTTPS simplu (urllib) + PyJWT: fără biblioteci Google în plus.

Autentificare:
- **cont de serviciu** (`GOOGLE_SERVICE_ACCOUNT_JSON` / `_FILE` în mediu): jeton prin JWT RS256. Atenție: un cont de
  serviciu nu are spațiu propriu în „My Drive” — folderul rădăcină trebuie să fie într-o **unitate partajată**
  (Shared Drive) unde contul e membru; altfel Drive răspunde `storageQuotaExceeded`;
- **OAuth** (`GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` în mediu + refresh token introdus în ecran, criptat în BD): fișierele
  stau în Drive-ul utilizatorului; folderul rădăcină poate lipsi (= rădăcina Drive-ului).

Nicio cheie nu stă în depozit. `transport` (injectabil) permite testarea fără rețea.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable

import jwt

from app.core.config import get_settings
from app.storage.base import StorageBackend, StorageError, StoredRef, join_path

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SCOPE = "https://www.googleapis.com/auth/drive"
TOKEN_URI = "https://oauth2.googleapis.com/token"
FOLDER_MIME = "application/vnd.google-apps.folder"
PREVIEW_MIMES = {"application/pdf", "image/png", "image/jpeg", "text/xml", "application/xml"}
Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def default_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": "contahub-storage", **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - doar https către Google
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        raise StorageError("Google Drive nu poate fi contactat de pe server") from None


def service_account_from_env() -> dict | None:
    s = get_settings()
    raw = s.google_service_account_json
    if not raw and s.google_service_account_file:
        try:
            with open(s.google_service_account_file, encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            raise StorageError("Fișierul GOOGLE_SERVICE_ACCOUNT_FILE nu poate fi citit") from None
    if not raw:
        return None
    try:
        info = json.loads(raw)
        info["client_email"], info["private_key"]  # noqa: B018 - validare
    except (ValueError, KeyError, TypeError):
        raise StorageError("Cheia contului de serviciu Google nu are formatul așteptat") from None
    return info


class GoogleDriveStorage(StorageBackend):
    provider = "google_drive"

    def __init__(
        self,
        *,
        auth_mode: str,
        root_id: str | None,
        service_account: dict | None = None,
        oauth: dict | None = None,  # {client_id, client_secret, refresh_token}
        transport: Transport = default_transport,
    ):
        self.auth_mode, self.transport = auth_mode, transport
        self.sa, self.oauth = service_account, oauth
        if auth_mode == "service_account":
            if not service_account:
                raise StorageError("Google Drive nu e configurat: lipsește cheia contului de serviciu (GOOGLE_SERVICE_ACCOUNT_JSON / _FILE) pe server")
            if not root_id:
                raise StorageError("Indicați folderul rădăcină (ID) dintr-o unitate partajată Google la care contul de serviciu are acces")
        elif auth_mode == "oauth":
            if not oauth or not all(oauth.get(k) for k in ("client_id", "client_secret", "refresh_token")):
                raise StorageError("OAuth Google nu e configurat: lipsesc GOOGLE_OAUTH_CLIENT_ID / _SECRET pe server sau refresh token-ul organizației")
        else:
            raise StorageError("Modul de autentificare Google trebuie să fie cont de serviciu sau OAuth")
        self.root_id = root_id or "root"
        self._token: tuple[str, float] | None = None
        self._folders: dict[tuple[str, str], str] = {}

    def _access_token(self) -> str:
        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        if self.auth_mode == "service_account":
            assert self.sa is not None
            now = int(time.time())
            uri = self.sa.get("token_uri", TOKEN_URI)
            claims = {"iss": self.sa["client_email"], "scope": SCOPE, "aud": uri, "iat": now, "exp": now + 3000}
            try:
                assertion = jwt.encode(claims, self.sa["private_key"], algorithm="RS256")
            except Exception:  # noqa: BLE001 - cheie invalidă
                raise StorageError("Cheia privată a contului de serviciu Google nu este validă") from None
            form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}
        else:
            assert self.oauth is not None
            form = {"grant_type": "refresh_token", **{k: self.oauth[k] for k in ("client_id", "client_secret", "refresh_token")}}
            uri = TOKEN_URI
        code, raw = self.transport("POST", uri, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(form).encode())
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = {}
        if code != 200 or "access_token" not in data:
            raise StorageError("Google a refuzat autentificarea (verificați cheia / refresh token-ul)")
        self._token = (data["access_token"], time.time() + int(data.get("expires_in", 3000)))
        return self._token[0]

    def _call(self, method: str, url: str, *, body: bytes | None = None, headers: dict | None = None) -> bytes:
        h = {"Authorization": f"Bearer {self._access_token()}", **(headers or {})}
        code, raw = self.transport(method, url, h, body)
        if code in (200, 201):
            return raw
        reason = ""
        try:
            err = json.loads(raw or b"{}").get("error", {})
            reason = (err.get("errors") or [{}])[0].get("reason", "") or err.get("message", "")
        except (ValueError, AttributeError):
            pass
        if code == 404:
            raise StorageError("Elementul nu a fost găsit în Google Drive (folder rădăcină greșit sau fără acces)")
        if code in (401, 403):
            if "storageQuotaExceeded" in reason:
                raise StorageError("Contul de serviciu nu are spațiu în „My Drive”: folosiți o unitate partajată (Shared Drive) sau OAuth")
            raise StorageError(f"Google Drive a refuzat accesul ({reason or code})")
        raise StorageError(f"Google Drive a răspuns cu eroarea {code} ({reason or 'necunoscută'})")

    def _json(self, *a, **kw) -> dict:
        try:
            return json.loads(self._call(*a, **kw))
        except ValueError:
            raise StorageError("Răspuns neașteptat de la Google Drive") from None

    @staticmethod
    def _q(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def _folder(self, parent: str, name: str) -> str:
        key = (parent, name)
        if key in self._folders:
            return self._folders[key]
        q = f"name = '{self._q(name)}' and '{self._q(parent)}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false"
        params = {"q": q, "fields": "files(id)", "pageSize": "1", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        found = self._json("GET", f"{API}?{urllib.parse.urlencode(params)}").get("files") or []
        if found:
            fid = found[0]["id"]
        else:
            meta = json.dumps({"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}).encode()
            fid = self._json("POST", f"{API}?supportsAllDrives=true&fields=id", body=meta, headers={"Content-Type": "application/json"})["id"]
        self._folders[key] = fid
        return fid

    def _ensure(self, parts: list[str]) -> str:
        cur = self.root_id
        for name in parts:
            cur = self._folder(cur, name)
        return cur

    def check(self) -> str:
        info = self._json("GET", f"{API}/{urllib.parse.quote(self.root_id)}?fields=id,name,mimeType&supportsAllDrives=true")
        if info.get("mimeType") != FOLDER_MIME:
            raise StorageError("ID-ul indicat nu este al unui folder Google Drive")
        return f"Google Drive: folder „{info.get('name', self.root_id)}”"

    def upload(self, parts, filename, data, mime):
        parent = self._ensure(parts)
        boundary = "contahub" + uuid.uuid4().hex
        meta = json.dumps({"name": filename, "parents": [parent]})
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: {mime or 'application/octet-stream'}\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--".encode()
        res = self._json(
            "POST", f"{UPLOAD_API}?uploadType=multipart&supportsAllDrives=true&fields=id,webViewLink", body=body,
            headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )  # fmt: skip
        return StoredRef(res["id"], res.get("webViewLink"), join_path(parts, filename))

    def to_sheet(self, parts: list[str], filename: str, data: bytes) -> dict:
        """Fișierul xlsx urcat și convertit în foaie Google (se poate edita și se poate arăta în program)."""
        parent = self._ensure(parts)
        boundary = "contahub" + uuid.uuid4().hex
        meta = json.dumps({"name": filename, "parents": [parent], "mimeType": SHEET_MIME})
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: {XLSX_MIME}\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--".encode()
        return self._json(
            "POST", f"{UPLOAD_API}?uploadType=multipart&supportsAllDrives=true&fields=id,webViewLink", body=body,
            headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )  # fmt: skip

    def replace_sheet(self, file_id: str, data: bytes) -> dict:
        """Același link, conținut nou (ce s-a scris în Google și nu s-a preluat se pierde)."""
        return self._json(
            "PATCH", f"{UPLOAD_API}/{urllib.parse.quote(file_id)}?uploadType=media&supportsAllDrives=true&fields=id,webViewLink",
            body=data, headers={"Content-Type": XLSX_MIME},
        )  # fmt: skip

    def export_xlsx(self, file_id: str) -> bytes:
        return self._call("GET", f"{API}/{urllib.parse.quote(file_id)}/export?mimeType={urllib.parse.quote(XLSX_MIME)}")

    def move(self, remote_id, parts, filename):
        fid = urllib.parse.quote(remote_id)
        cur = self._json("GET", f"{API}/{fid}?fields=parents&supportsAllDrives=true")
        parent = self._ensure(parts)
        old = [p for p in cur.get("parents", []) if p != parent]
        params = {"supportsAllDrives": "true", "fields": "id,webViewLink", "addParents": parent}
        if old:
            params["removeParents"] = ",".join(old)
        res = self._json(
            "PATCH", f"{API}/{fid}?{urllib.parse.urlencode(params)}", body=json.dumps({"name": filename}).encode(),
            headers={"Content-Type": "application/json"},
        )  # fmt: skip
        return StoredRef(res["id"], res.get("webViewLink"), join_path(parts, filename))

    def download(self, remote_id):
        return self._call("GET", f"{API}/{urllib.parse.quote(remote_id)}?alt=media&supportsAllDrives=true")

    def list_files(self, parts, skip=None):
        out: list[tuple[str, str]] = []

        def walk(folder: str, prefix: str, depth: int) -> None:
            token = None
            while True:
                params = {"q": f"'{self._q(folder)}' in parents and trashed = false", "fields": "nextPageToken,files(id,name,mimeType)",
                          "pageSize": "200", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}  # fmt: skip
                if token:
                    params["pageToken"] = token
                res = self._json("GET", f"{API}?{urllib.parse.urlencode(params)}")
                for f in res.get("files") or []:
                    if f.get("mimeType") == FOLDER_MIME:
                        if depth < 3 and not (depth == 0 and skip and f["name"] == skip):
                            walk(f["id"], f"{prefix}{f['name']}/", depth + 1)
                    elif not f.get("mimeType", "").startswith("application/vnd.google-apps"):
                        out.append((f["id"], f"{prefix}{f['name']}"))
                token = res.get("nextPageToken")
                if not token:
                    break

        walk(self._ensure(parts), "", 0)
        return out

    # ───────── răsfoirea Drive-ului (alegerea fișierelor de preluat și a folderului de salvare) ─────────

    def browse(self, folder: str | None) -> dict:
        """Conținutul unui folder: subfolderele, apoi fișierele (PDF, poze, XML), cu calea până la rădăcină.
        `folder` = None / "root" → „Drive-ul meu”; "shared" → „Partajate cu mine”."""
        fields = "nextPageToken,files(id,name,mimeType,size,modifiedTime,thumbnailLink,iconLink)"
        if folder == "shared":
            q, path, cur = "sharedWithMe = true and trashed = false", [{"id": "shared", "name": "Partajate cu mine"}], {"id": "shared", "name": "Partajate cu mine"}
        else:
            fid = folder or "root"
            q = f"'{self._q(fid)}' in parents and trashed = false"
            cur = self._json("GET", f"{API}/{urllib.parse.quote(fid)}?fields=id,name,parents,mimeType&supportsAllDrives=true")
            if cur.get("mimeType") and cur["mimeType"] != FOLDER_MIME:
                raise StorageError("Elementul ales nu este un folder")
            root_id = cur["id"] if fid == "root" else self._json("GET", f"{API}/root?fields=id").get("id")
            path = [{"id": "root" if cur["id"] == root_id else cur["id"], "name": "Drive-ul meu" if cur["id"] == root_id else cur.get("name", "")}]
            parent = (cur.get("parents") or [None])[0]
            for _ in range(12):  # calea până la rădăcină
                if not parent:
                    break
                if parent == root_id:
                    path.insert(0, {"id": "root", "name": "Drive-ul meu"})
                    break
                try:
                    p = self._json("GET", f"{API}/{urllib.parse.quote(parent)}?fields=id,name,parents&supportsAllDrives=true")
                except StorageError:
                    break  # folderul părinte nu e accesibil (partajat de altcineva)
                path.insert(0, {"id": p["id"], "name": p.get("name", "")})
                parent = (p.get("parents") or [None])[0]
            if path[0]["id"] != "root":
                path.insert(0, {"id": "shared", "name": "Partajate cu mine"})
        items, token = [], None
        while len(items) < 1000:
            params = {"q": q, "fields": fields, "pageSize": "200", "orderBy": "folder,name", "supportsAllDrives": "true",
                      "includeItemsFromAllDrives": "true"}  # fmt: skip
            if token:
                params["pageToken"] = token
            res = self._json("GET", f"{API}?{urllib.parse.urlencode(params)}")
            for f in res.get("files") or []:
                mime = f.get("mimeType", "")
                if mime != FOLDER_MIME and mime not in PREVIEW_MIMES:
                    continue  # doar folderele și facturile (PDF, poze, XML)
                items.append({"id": f["id"], "name": f.get("name", ""), "mime": mime, "is_folder": mime == FOLDER_MIME,
                              "size": int(f["size"]) if f.get("size") else None, "modified": f.get("modifiedTime"),
                              "thumbnail": f.get("thumbnailLink")})  # fmt: skip
            token = res.get("nextPageToken")
            if not token:
                break
        return {"folder": {"id": cur.get("id", folder), "name": path[-1]["name"]}, "path": path, "items": items}

    def meta(self, file_id: str) -> dict:
        return self._json("GET", f"{API}/{urllib.parse.quote(file_id)}?fields=id,name,mimeType,size&supportsAllDrives=true")
