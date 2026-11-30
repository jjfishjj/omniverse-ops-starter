from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _now(): return datetime.now(timezone.utc).isoformat()


class PromotionStore:
    def __init__(self,path,manifest_dir,ledger=None):self.path,self.manifest_dir,self.ledger,self._lock=Path(path),Path(manifest_dir),ledger,threading.Lock()
    def _read(self):return json.loads(self.path.read_text()) if self.path.exists() else []
    def _write(self,records):
        self.path.parent.mkdir(parents=True,exist_ok=True);tmp=self.path.with_suffix('.tmp');tmp.write_text(json.dumps(records,indent=2,ensure_ascii=False)+'\n');tmp.replace(self.path)
    def list(self):
        with self._lock:return {"ok":True,"promotions":list(reversed(self._read()))}
    def request(self,actor,source,target='STAGING',kind='PROMOTE',rollback_to=None):
        if target not in {'STAGING','PRODUCTION'}:raise ValueError('Unsupported promotion target')
        if kind not in {'PROMOTE','ROLLBACK'}:raise ValueError('Unsupported promotion kind')
        source_path=Path(source)
        if kind=='PROMOTE' and not source_path.exists():raise FileNotFoundError('Promotion source layer does not exist')
        digest=hashlib.sha256(source_path.read_bytes()).hexdigest() if source_path.exists() else None
        record={"id":uuid.uuid4().hex[:12],"kind":kind,"target":target,"source":str(source_path),"sourceSha256":digest,"rollbackTo":rollback_to,"requestedBy":actor,"requestedAt":_now(),"approvals":[],"status":"PENDING_APPROVAL"}
        with self._lock:records=self._read();records.append(record);self._write(records)
        if self.ledger:self.ledger.append('PROMOTION_REQUESTED',actor,record['id'],{"kind":kind,"target":target,"sourceSha256":digest,"rollbackTo":rollback_to})
        return record
    def approve(self,promotion_id,actor):
        with self._lock:
            records=self._read();record=next((item for item in records if item['id']==promotion_id),None)
            if not record:raise FileNotFoundError('Promotion not found')
            if record['status'] not in {'PENDING_APPROVAL','APPROVED'}:raise ValueError('Promotion cannot be approved in its current state')
            if actor==record['requestedBy']:raise PermissionError('Four-eyes rule: requester cannot approve')
            if any(item['actor']==actor for item in record['approvals']):raise ValueError('This manager has already approved')
            signature=hashlib.sha256(f"{record['id']}:{actor}:{record['sourceSha256']}:{len(record['approvals'])+1}".encode()).hexdigest()
            record['approvals'].append({"actor":actor,"at":_now(),"signature":signature})
            record['status']='READY_TO_PUBLISH' if len(record['approvals'])>=2 else 'APPROVED'
            if record['status']=='READY_TO_PUBLISH':record['manifest']=self._write_manifest(record)
            self._write(records)
        if self.ledger:self.ledger.append('PROMOTION_APPROVED',actor,record['id'],{"approvalCount":len(record['approvals']),"status":record['status']})
        return record
    def mark_published(self,promotion_id,actor,receipt):
        with self._lock:
            records=self._read();record=next((item for item in records if item['id']==promotion_id),None)
            if not record:raise FileNotFoundError('Promotion not found')
            if record['status']!='READY_TO_PUBLISH':raise ValueError('Two approvals are required before publish')
            record.update({"status":"PUBLISHED","publishedAt":_now(),"publishedBy":actor,"receipt":receipt});self._write(records)
        if self.ledger:self.ledger.append('PROMOTION_PUBLISHED',actor,record['id'],{"target":record['target'],"receipt":receipt})
        return record
    def attach_canary(self,promotion_id,result,rollback_id=None):
        with self._lock:
            records=self._read();record=next((item for item in records if item['id']==promotion_id),None)
            if not record:raise FileNotFoundError('Promotion not found')
            record['canary']=result
            if not result.get('ok'):record.update({'status':'CANARY_FAILED','automaticRollbackRequestId':rollback_id})
            else:record['status']='CANARY_PASSED'
            self._write(records);return record
    def _write_manifest(self,record):
        self.manifest_dir.mkdir(parents=True,exist_ok=True);path=self.manifest_dir/f"promotion_{record['id']}.json"
        payload={key:record.get(key) for key in ('id','kind','target','source','sourceSha256','rollbackTo','requestedBy','requestedAt','approvals')};payload['productionSourceImmutable']=True
        path.write_text(json.dumps(payload,indent=2,ensure_ascii=False)+'\n');return str(path)
