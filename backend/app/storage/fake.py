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

    def to_sheet(self, parts, filename, data):
        """Ca Google Drive: xlsx → foaie Google (aici rămâne xlsx)."""
        self.calls.append("to_sheet")
        self._maybe_fail()
        rid = self.put(join_path(parts, filename), data)
        return {"id": rid, "webViewLink": f"https://docs.example/{rid}/edit"}

    def replace_sheet(self, file_id, data):
        self.calls.append("replace_sheet")
        self._maybe_fail()
        self.files[file_id] = (self.files[file_id][0], data)
        return {"id": file_id, "webViewLink": f"https://docs.example/{file_id}/edit"}

    def export_xlsx(self, file_id):
        return self.download(file_id)

    def put(self, path: str, data: bytes) -> str:
        """Pune un fișier „de mână” (ca utilizatorul care îl urcă în Drive)."""
        self._n += 1
        rid = f"mem-{self._n}"
        self.files[rid] = (path, data)
        return rid

    def list_files(self, parts, skip=None):
        prefix = join_path(parts, "")
        out = []
        for rid, (path, _) in self.files.items():
            if path.startswith(prefix):
                rel = path[len(prefix):]
                if skip and rel.split("/")[0] == skip:
                    continue
                out.append((rid, rel))
        return sorted(out, key=lambda x: x[1])
