from __future__ import annotations

import json,os,threading,urllib.request,uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path

def _now():return datetime.now(timezone.utc)

class NotificationService:
    def __init__(self,log_path):self.log_path,self.queue_path,self._lock=Path(log_path),Path(log_path).with_name('notification_queue.json'),threading.Lock()
    def _read(self,path):return json.loads(path.read_text()) if path.exists() else []
    def _write(self,path,records):path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(records,indent=2)+'\n');tmp.replace(path)
    def _endpoint(self,channel):return os.getenv('AIRPORT_SLACK_WEBHOOK_URL' if channel=='slack' else 'AIRPORT_TEAMS_WEBHOOK_URL','').strip()
    def _body(self,channel,item):
        category=item.get('category','ACL')
        text=f"[Airport {category} HIGH] {item['title']} · {item.get('subject') or ''}"
        return {"text":text} if channel=='slack' else {"type":"message","attachments":[{"contentType":"application/vnd.microsoft.card.adaptive","content":{"type":"AdaptiveCard","version":"1.4","body":[{"type":"TextBlock","weight":"Bolder","text":text}]}}]}
    def notify_high_risk(self,alerts):
        with self._lock:
            queue=self._read(self.queue_path);existing={(item['alertId'],item['channel']) for item in queue}
            for alert in alerts:
                for channel in ('slack','teams'):
                    if (alert['id'],channel) in existing:continue
                    queue.append({"id":uuid.uuid4().hex,"alertId":alert['id'],"channel":channel,"category":alert.get('category','ACL'),"title":alert['title'],"subject":alert.get('issue',{}).get('subject') or alert.get('issue',{}).get('url'),"attempts":0,"status":"PENDING","nextAttemptAt":_now().isoformat()})
            self._write(self.queue_path,queue)
        return self.retry_due()
    def retry_due(self,force=False):
        results=[]
        with self._lock:
            queue=self._read(self.queue_path);deliveries=self._read(self.log_path);now=_now()
            for item in queue:
                if item['status']=='SENT' or (item['status']=='DEAD_LETTER' and not force):continue
                if not force and datetime.fromisoformat(item['nextAttemptAt'])>now:continue
                url=self._endpoint(item['channel']);item['attempts']+=1;result={"at":now.isoformat(),"queueId":item['id'],"channel":item['channel'],"alertId":item['alertId'],"attempt":item['attempts']}
                if not url:item.update({"status":"DISABLED","nextAttemptAt":(now+timedelta(hours=1)).isoformat()});result['status']='DISABLED'
                else:
                    try:
                        req=urllib.request.Request(url,json.dumps(self._body(item['channel'],item)).encode(),{"Content-Type":"application/json","Idempotency-Key":item['id']})
                        with urllib.request.urlopen(req,timeout=5) as response:
                            if response.status>=300:raise RuntimeError(f'HTTP {response.status}')
                        item['status']=result['status']='SENT';item['sentAt']=now.isoformat()
                    except Exception as exc:
                        item['status']='DEAD_LETTER' if item['attempts']>=5 else 'RETRY';item['nextAttemptAt']=(now+timedelta(minutes=min(60,2**item['attempts']))).isoformat();result.update({"status":item['status'],"error":str(exc)[:180]})
                deliveries.append(result);results.append(result)
            self._write(self.queue_path,queue);self._write(self.log_path,deliveries)
        return results
    def status(self):
        with self._lock:
            queue=self._read(self.queue_path);return {"ok":True,"configured":{"slack":bool(self._endpoint('slack')),"teams":bool(self._endpoint('teams'))},"pending":sum(item['status'] in {'PENDING','RETRY','DISABLED'} for item in queue),"deadLetter":sum(item['status']=='DEAD_LETTER' for item in queue),"sent":sum(item['status']=='SENT' for item in queue)}
