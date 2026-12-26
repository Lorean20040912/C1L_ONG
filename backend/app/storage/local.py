"""Folder local pe server: fișierele se pun în `STORAGE_LOCAL_ROOT/<subfolder organizație>/<cale>`.

Identificatorul fișierului este calea relativă la rădăcină; mutarea = redenumirea (`os.replace`). Calea e
verificată să rămână în interiorul rădăcinii (fără `..`, fără legături simbolice în afara ei).
"""

import os
from pathlib import Path

from app.storage.base import StorageBackend, StorageError, StoredRef, join_path, safe_name


class LocalFolderStorage(StorageBackend):
    provider = "local"

    def __init__(self, root: str | None, subfolder: str | None = None):
        if not root:
            raise StorageError("Stocarea locală nu e disponibilă: administratorul serverului trebuie să seteze STORAGE_LOCAL_ROOT")
        self.root = Path(root).resolve()
        base = self.root / safe_name(subfolder, "originale") if subfolder else self.root
        self.base = base.resolve()
        if self.base != self.root and self.root not in self.base.parents:
            raise StorageError("Folderul organizației iese din rădăcina permisă")

    def _abs(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if self.root not in p.parents:
            raise StorageError("Cale în afara rădăcinii de stocare")
        return p

    def check(self) -> str:
        try:
            self.base.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"Folderul local nu poate fi creat: {exc.strerror or exc}") from None
        if not os.access(self.base, os.W_OK):
            raise StorageError("Folderul local nu este scriptibil")
        return f"Folder local: {self.base}"

    def _target(self, parts: list[str], filename: str) -> tuple[str, Path]:
        rel = str(self.base.relative_to(self.root) / join_path([safe_name(p) for p in parts], safe_name(filename)))
        return rel, self._abs(rel)

    def upload(self, parts, filename, data, mime):
        rel, path = self._target(parts, filename)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as exc:
            raise StorageError(f"Scrierea în folderul local a eșuat: {exc.strerror or exc}") from None
        return StoredRef(rel, None, join_path(parts, filename))

    def move(self, remote_id, parts, filename):
        src = self._abs(remote_id)
        if not src.is_file():
            raise StorageError("Fișierul nu mai există în folderul local")
        rel, dst = self._target(parts, filename)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
        except OSError as exc:
            raise StorageError(f"Mutarea în folderul local a eșuat: {exc.strerror or exc}") from None
        return StoredRef(rel, None, join_path(parts, filename))

    def download(self, remote_id):
        p = self._abs(remote_id)
        if not p.is_file():
            raise StorageError("Fișierul nu mai există în folderul local")
        return p.read_bytes()

    def list_files(self, parts, skip=None):
        folder = self._abs(str(self.base.relative_to(self.root) / "/".join(safe_name(p) for p in parts)))
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"Folderul local nu poate fi creat: {exc.strerror or exc}") from None
        out = []
        for p in sorted(folder.rglob("*")):
            rel = p.relative_to(folder)
            if p.is_file() and not p.is_symlink() and not (skip and rel.parts[0] == skip):
                out.append((str(p.relative_to(self.root)), str(rel)))
        return out
