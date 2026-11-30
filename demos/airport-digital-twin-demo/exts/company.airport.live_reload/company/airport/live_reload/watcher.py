from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileStamp:
    modified_ns: int
    size: int


class FileChangeDetector:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self._stamp = None

    def reset(self, path=None):
        if path is not None:
            self.path = Path(path).expanduser().resolve()
        self._stamp = None

    def sample(self):
        try:
            stat = self.path.stat()
        except OSError:
            return "missing"
        current = FileStamp(stat.st_mtime_ns, stat.st_size)
        if self._stamp is None:
            self._stamp = current
            return "initial"
        if current != self._stamp:
            self._stamp = current
            return "changed"
        return "unchanged"


def find_default_session_layer(start_path):
    start = Path(start_path).resolve()
    for parent in [start, *start.parents]:
        candidate = parent / "usd" / "runtime" / "live_session.usda"
        if candidate.exists() or (parent / "usd" / "runtime").is_dir():
            return candidate
    return start / "live_session.usda"
