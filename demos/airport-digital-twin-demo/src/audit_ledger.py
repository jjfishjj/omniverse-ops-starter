from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path


class AuditLedger:
    def __init__(self, path): self.path, self._lock = Path(path), threading.Lock()
    def _read(self): return json.loads(self.path.read_text()) if self.path.exists() else []
    def append(self, event, actor, subject, details=None):
        with self._lock:
            records = self._read(); previous = records[-1]["hash"] if records else "GENESIS"
            record = {"sequence": len(records) + 1, "at": datetime.now(timezone.utc).isoformat(), "event": event, "actor": actor, "subject": subject, "details": details or {}, "previousHash": previous}
            canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            record["hash"] = hashlib.sha256(canonical).hexdigest(); records.append(record)
            self.path.parent.mkdir(parents=True, exist_ok=True); temp = self.path.with_suffix(".tmp"); temp.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n"); temp.replace(self.path)
            return record
    def verify(self):
        records = self._read(); previous = "GENESIS"
        for record in records:
            candidate = {key: value for key, value in record.items() if key != "hash"}
            digest = hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
            if record.get("previousHash") != previous or not __import__("hmac").compare_digest(record.get("hash", ""), digest): return {"ok": False, "count": len(records), "brokenAt": record.get("sequence")}
            previous = record["hash"]
        return {"ok": True, "count": len(records), "headHash": previous}
    def list(self): return {"ok": True, "records": list(reversed(self._read())), "integrity": self.verify()}
