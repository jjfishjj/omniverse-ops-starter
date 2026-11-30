from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class StagingPublisher:
    def __init__(self, config_path, status_path, review_layer): self.config_path,self.status_path,self.review_layer=Path(config_path),Path(status_path),Path(review_layer)
    def config(self):
        data=json.loads(self.config_path.read_text()); env=os.getenv("OMNIVERSE_NUCLEUS_URL","").rstrip("/")
        if env: data.update({"enabled":True,"nucleusBaseUrl":env})
        data["credentialsConfigured"]=bool(os.getenv("OMNIVERSE_NUCLEUS_URL"));return data
    def status(self):
        return json.loads(self.status_path.read_text()) if self.status_path.exists() else {"ok":True,"state":"NOT_PUBLISHED","config":self.config()}
    def prepare(self, actor, ledger_integrity):
        config=self.config()
        if not ledger_integrity.get("ok"):raise ValueError("Audit ledger integrity verification failed")
        if not self.review_layer.exists():raise FileNotFoundError("Review Stage layer does not exist")
        target=f"{config['nucleusBaseUrl']}/{config['stagingLayer']}" if config.get("nucleusBaseUrl") else None
        payload={"ok":True,"state":"DRY_RUN_READY" if config.get("publishMode")=="DRY_RUN" else "READY_FOR_OMNIVERSE_AGENT","preparedAt":datetime.now(timezone.utc).isoformat(),"preparedBy":actor,"source":str(self.review_layer),"target":target,"productionModified":False,"ledger":ledger_integrity}
        self.status_path.parent.mkdir(parents=True,exist_ok=True);self.status_path.write_text(json.dumps(payload,indent=2)+"\n");return payload
