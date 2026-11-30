import hashlib,hmac,json,os,threading,urllib.request
from datetime import datetime,timezone
from pathlib import Path

class SiemExporter:
    def __init__(self,state_path):self.state_path,self._lock=Path(state_path),threading.Lock()
    def mode(self):return 'SENTINEL' if os.getenv('AIRPORT_SENTINEL_WORKSPACE_ID') else ('SPLUNK' if os.getenv('AIRPORT_SPLUNK_HEC_URL') else 'DISABLED')
    def configured(self):return self.mode()!='DISABLED'
    def _state(self):return json.loads(self.state_path.read_text()) if self.state_path.exists() else {'lastSequence':0,'sent':0,'failed':0}
    def _write(self,state):self.state_path.parent.mkdir(parents=True,exist_ok=True);self.state_path.write_text(json.dumps(state,indent=2)+'\n')
    def sync(self,records):
        with self._lock:
            state=self._state();pending=[r for r in records if r['sequence']>state['lastSequence']]
            if not pending:return {'ok':True,'mode':self.mode(),'sent':0,'state':state}
            if not self.configured():return {'ok':True,'mode':'DISABLED','sent':0,'pending':len(pending),'state':state}
            try:
                if self.mode()=='SPLUNK':
                    url=os.environ['AIRPORT_SPLUNK_HEC_URL'];token=os.environ['AIRPORT_SPLUNK_HEC_TOKEN'];body=b'\n'.join(json.dumps({'event':r,'sourcetype':'airport:digital-twin:governance'}).encode() for r in pending);headers={'Authorization':f'Splunk {token}','Content-Type':'application/json'}
                else:
                    workspace=os.environ['AIRPORT_SENTINEL_WORKSPACE_ID'];key=os.environ['AIRPORT_SENTINEL_SHARED_KEY'];url=f'https://{workspace}.ods.opinsights.azure.com/api/logs?api-version=2016-04-01';body=json.dumps(pending).encode();date=datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT');canonical=f'POST\n{len(body)}\napplication/json\nx-ms-date:{date}\n/api/logs'.encode();digest=hmac.new(__import__('base64').b64decode(key),canonical,hashlib.sha256).digest();headers={'Authorization':f'SharedKey {workspace}:{__import__("base64").b64encode(digest).decode()}','Content-Type':'application/json','Log-Type':'AirportDigitalTwinGovernance','x-ms-date':date}
                with urllib.request.urlopen(urllib.request.Request(url,body,headers),timeout=8) as response:
                    if response.status>=300:raise RuntimeError(f'HTTP {response.status}')
                state.update({'lastSequence':pending[-1]['sequence'],'sent':state['sent']+len(pending),'lastSyncAt':datetime.now(timezone.utc).isoformat()});self._write(state);return {'ok':True,'mode':self.mode(),'sent':len(pending),'state':state}
            except Exception as exc:state['failed']+=len(pending);state['lastError']=str(exc)[:200];self._write(state);return {'ok':False,'mode':self.mode(),'sent':0,'pending':len(pending),'error':state['lastError'],'state':state}
    def status(self):return {'ok':True,'mode':self.mode(),'configured':self.configured(),'state':self._state()}
