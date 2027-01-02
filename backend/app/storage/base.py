"""Interfața abstractă de stocare a originalelor documentelor.

Restul aplicației vorbește doar cu `StorageBackend`; implementările sunt Google Drive (`gdrive.py`), folderul
local (`local.py`) și cea în memorie pentru teste (`fake.py`). O cale este o listă de foldere (`parts`):
`[organizație, grant, linie de buget, an-lună]`; fișierul se identifică apoi prin `remote_id`.
"""

import re
from dataclasses import dataclass


class StorageError(Exception):
    """Eroare de stocare, cu mesaj în română (se afișează în ecranul de stare)."""


@dataclass
class StoredRef:
    remote_id: str
    url: str | None  # linkul de deschidere (Drive: webViewLink); None = se servește prin API
    path: str  # calea logică completă „a/b/c/fișier”


class StorageBackend:
    provider = "abstract"

    def check(self) -> str:
        """Verifică accesul la rădăcină; întoarce un mesaj scurt sau ridică `StorageError`."""
        raise NotImplementedError

    def upload(self, parts: list[str], filename: str, data: bytes, mime: str | None) -> StoredRef:
        raise NotImplementedError

    def move(self, remote_id: str, parts: list[str], filename: str) -> StoredRef:
        """Mută și redenumește fișierul existent (același conținut, același id)."""
        raise NotImplementedError

    def download(self, remote_id: str) -> bytes:
        raise NotImplementedError

    def list_files(self, parts: list[str], skip: str | None = None) -> list[tuple[str, str]]:
        """Fișierele din folderul `parts` și subfolderele lui (fără subfolderul `skip`): [(id, cale relativă)].
        Folderul se creează dacă lipsește."""
        raise NotImplementedError


_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_name(value: str | None, fallback: str = "fără nume", limit: int = 80) -> str:
    """Nume de folder / fișier sigur: fără separatori de cale, spații multiple, puncte la capete."""
    cleaned = _BAD.sub(" ", value or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:limit].strip(" .") or fallback


def join_path(parts: list[str], filename: str) -> str:
    return "/".join([*parts, filename])
