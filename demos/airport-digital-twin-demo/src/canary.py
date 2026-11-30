from datetime import datetime,timezone

def evaluate_canary(receipt,max_latency_ms=5000):
    checks=[
      {'id':'stage-open','ok':receipt.get('stageOpened') is True},
      {'id':'usd-validation','ok':receipt.get('usdValidation')=='PASS'},
      {'id':'asset-errors','ok':int(receipt.get('assetErrors',999))==0},
      {'id':'latency','ok':int(receipt.get('latencyMs',999999))<=max_latency_ms},
    ]
    return {'ok':all(item['ok'] for item in checks),'checkedAt':datetime.now(timezone.utc).isoformat(),'checks':checks,'receipt':receipt}
