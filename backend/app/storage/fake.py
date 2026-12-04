"""Stocare în memorie: pentru teste (nu atinge discul și poate simula erori)."""

from app.storage.base import StorageBackend, StorageError, StoredRef, join_path


class InMemoryStorage(StorageBackend):
    provider = "memory"

    def __init__(self) -> None:
        self.files: dict[str, tuple[str, bytes]] = {}  # id -> (cale, conținut)
        self.fail_next = 0  # câte operații următoare să eșueze (simulează erori de rețea)
        self.calls: list[str] = []
        self._n = 0

    def _maybe_fail(self) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise StorageError("eroare simulată de stocare")

    def check(self) -> str:
        self._maybe_fail()
        return "Stocare în memorie (test)"

    def upload(self, parts, filename, data, mime):
        self.calls.append("upload")
        self._maybe_fail()
        self._n += 1
        rid = f"mem-{self._n}"
        path = join_path(parts, filename)
        self.files[rid] = (path, data)
        return StoredRef(rid, f"https://drive.example/{rid}", path)

    def move(self, remote_id, parts, filename):
        self.calls.append("move")
        self._maybe_fail()
        if remote_id not in self.files:
            raise StorageError("Fișierul nu mai există în stocare")
        path = join_path(parts, filename)
        self.files[remote_id] = (path, self.files[remote_id][1])
        return StoredRef(remote_id, f"https://drive.example/{remote_id}", path)

    def download(self, remote_id):
        if remote_id not in self.files:
            raise StorageError("Fișierul nu mai există în stocare")
        return self.files[remote_id][1]
