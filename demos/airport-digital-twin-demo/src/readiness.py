import os
from pathlib import Path

GUIDES={
 'tenant':{'platform':'Microsoft Entra admin center／Okta Admin Console','steps':['建立 Web OIDC Application','設定 Redirect URI 與 groups claim','由 OIDC Gateway 驗證 Token 並注入受信任標頭'],'env':'export AIRPORT_IDENTITY_MODE=oidc-proxy\nexport AIRPORT_OIDC_CLIENT_ID=<client-id>\nexport AIRPORT_ENTRA_TENANT_ID=<tenant-id>\n# 或 export AIRPORT_OKTA_DOMAIN=<company.okta.com>\nexport AIRPORT_OIDC_PROXY_SECRET=<secret-manager-reference>'},
 'nucleus':{'platform':'NVIDIA Omniverse／Nucleus 管理主機','steps':['建立 AirportDigitalTwin Staging 專案路徑','授予發布代理最小必要寫入權限','在受控主機測試 omni.client.stat 與 Dry-run'],'env':'export OMNIVERSE_NUCLEUS_URL=omniverse://<nucleus-host>/Projects/AirportDigitalTwin\nexport OMNIVERSE_KIT_BASE_IMAGE=<approved-kit-image>'},
 'webhook':{'platform':'Slack App／Microsoft Teams Workflows','steps':['建立限定治理頻道的 Incoming Webhook','將 URL 存入 Secret Manager','執行測試告警並確認重送與 Dead Letter'],'env':'export AIRPORT_SLACK_WEBHOOK_URL=<secret-manager-reference>\nexport AIRPORT_TEAMS_WEBHOOK_URL=<secret-manager-reference>'},
 'signing':{'platform':'企業 PKI／OIDC Gateway／Secret Manager','steps':['為每台 Agent 核發獨立 mTLS 憑證或 OIDC Workload Identity','Gateway 驗證身分後移除外部標頭並注入受信任 Claims','設定短效憑證輪替、撤銷與 Legacy Token 關閉程序'],'env':'export AIRPORT_SIGNING_SECRET=<secret-manager-reference>\nexport AIRPORT_WORKLOAD_PROXY_SECRET=<secret-manager-reference>\nexport AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0'},
 'groups':{'platform':'Entra Groups／Okta Groups','steps':['建立五個 airport-* 群組','將群組 Claim 映射至應用角色','以各部門測試帳號驗證最小權限'],'env':'# Required groups\n# airport-viewers\n# airport-operations\n# airport-ground\n# airport-facilities\n# airport-management'},
 'siem':{'platform':'Microsoft Sentinel／Splunk Enterprise','steps':['建立專用 Log Analytics Table 或 HEC Source','將 Connector 憑證存入 Secret Manager','確認事件 Sequence、雜湊與告警規則'],'env':'# Sentinel\nexport AIRPORT_SENTINEL_WORKSPACE_ID=<workspace-id>\nexport AIRPORT_SENTINEL_SHARED_KEY=<secret-manager-reference>\n# 或 Splunk\nexport AIRPORT_SPLUNK_HEC_URL=https://<splunk-host>:8088/services/collector\nexport AIRPORT_SPLUNK_HEC_TOKEN=<secret-manager-reference>'},
 'agent':{'platform':'受控 RTX／Omniverse 主機','steps':['指定企業核准的 Omniverse Kit Image','核發唯一 SPIFFE／URN Workload ID 並掛載短效 mTLS 或 OIDC 憑證','以 read-only、no-new-privileges 啟動並驗證撤銷後無法領取工作'],'env':'export OMNIVERSE_KIT_BASE_IMAGE=<approved-kit-image>\nexport AIRPORT_AGENT_WORKLOAD_ID=spiffe://<trust-domain>/agents/<agent-id>\nexport AIRPORT_AGENT_AUTH_METHOD=mtls\ndocker compose -f deploy/nucleus-agent/compose.example.yaml config'},
}

def deployment_readiness(root,policy,identity,notifications,staging,siem,workload_identities=None):
    groups={item.get('group') for item in policy.get('roles',{}).values()};required={'airport-viewers','airport-operations','airport-ground','airport-facilities','airport-management'}
    workload_status=workload_identities.list() if workload_identities else None
    production_workload=bool(workload_status and any(item.get('productionEligible') for item in workload_status.get('identities',[])))
    checks=[
      {'id':'tenant','label':'Entra／Okta OIDC Tenant','ok':identity.readiness().get('productionReady',False),'detail':identity.readiness().get('mode')},
      {'id':'nucleus','label':'Nucleus Staging URL','ok':staging.config().get('credentialsConfigured',False),'detail':staging.config().get('nucleusBaseUrl') or 'OMNIVERSE_NUCLEUS_URL 未設定'},
      {'id':'webhook','label':'Teams／Slack Webhook','ok':any(notifications.status()['configured'].values()),'detail':notifications.status()['configured']},
      {'id':'signing','label':'簽章與 Workload Gateway 信任','ok':all(os.getenv(k) for k in ('AIRPORT_SIGNING_SECRET','AIRPORT_WORKLOAD_PROXY_SECRET')) and os.getenv('AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN','0')!='1','detail':'Unique workload identity; shared Deploy Token disabled'},
      {'id':'groups','label':'企業群組映射','ok':required<=groups,'detail':sorted(required-groups) or '5 groups mapped'},
      {'id':'siem','label':'SIEM／SOC Connector','ok':siem.configured(),'detail':siem.mode()},
      {'id':'agent','label':'受控 Omniverse Agent Workload Identity','ok':(Path(root)/'deploy/nucleus-agent/Dockerfile').exists() and (production_workload if workload_identities else True),'detail':'Active production-eligible identity' if production_workload else 'Container definition available; production identity required'},
    ]
    for item in checks:item['guide']=GUIDES[item['id']]
    passed=sum(item['ok'] for item in checks);return {'ok':True,'ready':passed==len(checks),'score':round(passed/len(checks)*100),'passed':passed,'total':len(checks),'checks':checks}
