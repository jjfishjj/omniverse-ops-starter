#!/usr/bin/env python3
"""Run with Omniverse Kit Python, where omni.client is available."""
import argparse,json,hashlib
from pathlib import Path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('manifest');parser.add_argument('--nucleus-base',required=True);parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    manifest=json.loads(Path(args.manifest).read_text());source=Path(manifest['source']);actual=hashlib.sha256(source.read_bytes()).hexdigest()
    if actual!=manifest['sourceSha256']:raise SystemExit('Source digest differs from approved manifest')
    relative='usd/staging/airport_staging.usda' if manifest['target']=='STAGING' else 'usd/production/approved_changes.usda';target=f"{args.nucleus_base.rstrip('/')}/{relative}"
    if not args.execute:print(json.dumps({'ok':True,'mode':'DRY_RUN','source':str(source),'target':target,'sha256':actual},indent=2));return
    import omni.client
    result=omni.client.copy(str(source),target,omni.client.CopyBehavior.OVERWRITE)
    if result!=omni.client.Result.OK:raise SystemExit(f'Nucleus copy failed: {result}')
    stat_result,entry=omni.client.stat(target)
    if stat_result!=omni.client.Result.OK:raise SystemExit(f'Nucleus verification failed: {stat_result}')
    print(json.dumps({'ok':True,'mode':'EXECUTED','target':target,'sha256':actual,'version':getattr(entry,'version',None)},indent=2))
if __name__=='__main__':main()
