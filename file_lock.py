"""Small cross-platform file lock used by scheduler and outbox drain."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import IO, Any

from analysis_contract import format_utc


class FileLock:
    """Exclusive non-blocking file lock; OS releases it if the process dies."""

    def __init__(self, path: Path, *, metadata: dict[str, Any] | None = None) -> None:
        self.path = Path(path)
        self.metadata = dict(metadata or {})
        self._file: IO[bytes] | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Windows msvcrt requires at least one byte to lock; Unix flock does not care.
        self._file = open(self.path, "a+b")
        self._file.seek(0, os.SEEK_END)
        if self._file.tell() == 0:
            self._file.write(b"0")
            self._file.flush()
        self._file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]
            self._file.seek(0)
            self._file.truncate()
            payload: dict[str, Any] = {
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "started_at": format_utc(),
            }
            payload.update(self.metadata)
            self._file.write(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            self._file.flush()
            return True
        except OSError:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None
            return False

    def release(self) -> None:
        if self._file is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)  # type: ignore[attr-defined]
        finally:
            self._file.close()
            self._file = None

    def __enter__(self) -> FileLock:
        if not self.acquire():
            raise RuntimeError(f"锁已被占用: {self.path}")
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.release()

