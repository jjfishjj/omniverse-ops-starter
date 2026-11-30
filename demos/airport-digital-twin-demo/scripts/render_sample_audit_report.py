#!/usr/bin/env python3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"src"))
from audit_export import export_pdf

sample={"ok":True,"readOnly":True,"snapshotId":"sample-management-report","overall":"REVIEW","auditedAt":"2026-08-04T08:00:00Z","receivedAt":"2026-08-04T08:00:04Z","summary":{"match":3,"missing":1,"excess":1,"errors":0},"drift":{"riskScore":12,"riskDelta":8},"baselineDrift":{"riskDelta":8},"entries":[{"url":"omniverse://demo/Projects/Airport/usd/departments/operations.usda","status":"EXCESS_ACCESS","checks":[{"subject":"airport-operations","expected":"WRITE","actual":"WRITE","status":"MATCH"},{"subject":"temporary-vendor","expected":"NO_ACCESS","actual":"ADMIN","status":"UNEXPECTED_SUBJECT"}]},{"url":"omniverse://demo/Projects/Airport/usd/departments/facilities.usda","status":"MISSING_OR_INSUFFICIENT","checks":[{"subject":"airport-facilities","expected":"WRITE","actual":"READ","status":"MISSING_OR_INSUFFICIENT"}]}],"groups":[]}
output=ROOT/"tmp"/"pdfs"/"acl-audit-management-report-sample.pdf";output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes(export_pdf(sample));print(output)
